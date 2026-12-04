"""主力/次主力期限结构：年化展期收益、次主力选取、流动性保护与过滤器 F。

设计 §5.8 期限结构过滤 F。次主力 = 到期晚于主力的合约中前一交易日持仓量最大者；价格取主力与次主力
前一交易日日线收盘价；次主力成交量 < 主力成交量 × `min_next_volume_ratio`（0.10）或无成交时，当日该品种
不使用期限结构过滤（信号不否决、不降权），并记录原因。

另提供设计 §3.2、§3.10 第 4 条的次主力日线与 `next_main(product, day)`：策略 F、I 与 `02-risk.md` §4.5
第 13 条换月窗口共用同一选取规则（到期晚于主力且前一交易日 `close_oi` 最大）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Mapping, Sequence

import pandas as pd

from cta.clock import from_ns
from cta.config import TermCfg
from cta.data.store import KlineStore
from cta.data.sync import product_of

#: 次主力日线列（设计 §3.2、§3.10 第 4 条）。
NEXT_MAIN_COLUMNS: tuple[str, ...] = ("trading_day", "contract", "close", "volume", "close_oi")

#: 过滤模式（设计 §5.8）。
MODES: tuple[str, ...] = ("off", "veto", "damp")
#: `damp` 模式的 score 系数（设计 §5.8）。
DAMP_FACTOR = 0.5


def expiry_days(expiry_a: int, expiry_b: int) -> int:
    """两个到期日（YYYYMMDD）之间的自然日数，取绝对值。"""
    a = date(int(expiry_a) // 10000, (int(expiry_a) // 100) % 100, int(expiry_a) % 100)
    b = date(int(expiry_b) // 10000, (int(expiry_b) // 100) % 100, int(expiry_b) % 100)
    return abs((b - a).days)


def annualized_roll_yield(p_main: float, p_next: float, days_between_expiry: int) -> float | None:
    """年化展期收益 `ry = (P_main − P_next) / P_next × 365 / days`（设计 §5.8）；分母非法返回 None。"""
    if days_between_expiry <= 0 or p_next is None or p_next == 0:
        return None
    return (float(p_main) - float(p_next)) / float(p_next) * 365.0 / float(days_between_expiry)


def select_next_contract(
    main_contract: str,
    candidates: Sequence[str],
    expiry_of: Callable[[str], int | None],
    prev_oi_of: Callable[[str], int | None],
) -> str | None:
    """次主力：到期日晚于主力的合约中，前一交易日持仓量最大者（设计 §5.8）。"""
    main_expiry = expiry_of(main_contract)
    best: tuple[float, str] | None = None
    for contract in candidates:
        if contract == main_contract:
            continue
        expiry = expiry_of(contract)
        if expiry is None:
            continue
        if main_expiry is not None and expiry <= main_expiry:
            continue
        oi = prev_oi_of(contract)
        if oi is None:
            continue
        if best is None or float(oi) > best[0]:
            best = (float(oi), str(contract))
    return None if best is None else best[1]


def liquidity_ok(main_volume: float | None, next_volume: float | None, min_ratio: float) -> bool:
    """流动性保护（设计 §5.8）：次主力无成交或成交量 < 主力 × 比例时不使用期限结构过滤。"""
    if next_volume is None or main_volume is None:
        return False
    if float(next_volume) <= 0:
        return False
    return float(next_volume) >= float(main_volume) * float(min_ratio)


def expiry_day(meta: Mapping[str, Mapping[str, Any]], contract: str) -> int | None:
    """`contracts.json` 的 `expire_datetime`（Unix 秒）→ 到期日 YYYYMMDD（北京时间，规则页 K5）。"""
    item = meta.get(contract) or {}
    value = item.get("expire_datetime")
    if value is None:
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    if seconds != seconds or seconds <= 0:
        return None
    return int(from_ns(int(seconds) * 1_000_000_000).strftime("%Y%m%d"))


def local_contracts(
    store: KlineStore,
    product: str,
    contracts: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[str]:
    """本地库中属于该品种且有日线文件的具体合约（排序保证确定性，设计 §3.10 第 4 条）。"""
    meta = store.load_contracts() if contracts is None else contracts
    names = [
        str(name)
        for name in meta
        if "@" not in str(name)
        and product_of(str(name)) == product
        and store.kline_path(str(name), "1d").is_file()
    ]
    return sorted(names)


def prev_day_daily(store: KlineStore, contract: str, trading_day: int) -> tuple[int, float, float, float] | None:
    """该合约在 `trading_day` 之前最后一根有成交日线：(trading_day, close, volume, close_oi)（设计 §5.8）。"""
    series = store.load(contract, "1d")
    if series.empty:
        return None
    usable = series[(series["trading_day"] < int(trading_day)) & (series["volume"] > 0)]
    if usable.empty:
        return None
    row = usable.iloc[-1]
    return int(row["trading_day"]), float(row["close"]), float(row["volume"]), float(row["close_oi"])


def _main_from_rolls(store: KlineStore, product: str, trading_day: int) -> str:
    """换月表中 `trading_day ≤ day` 的最后一条合约（设计 §3.5 第 1 条）。"""
    frame = store.load_rolls(product)
    if frame.empty:
        return ""
    usable = frame[frame["trading_day"] <= int(trading_day)]
    source = usable if not usable.empty else frame.iloc[[0]]
    return str(source["contract"].iloc[-1])


def next_main(
    product: str,
    trading_day: int,
    store: KlineStore,
    *,
    main_contract: str | None = None,
    contracts: Mapping[str, Mapping[str, Any]] | None = None,
    candidates: Sequence[str] | None = None,
) -> str | None:
    """次主力合约（设计 §3.2、§5.8、`02-risk.md` §4.5 第 13 条共用同一规则）。

    条件：到期日晚于主力、前一交易日 `close_oi` 最大；持仓量相同时取到期更晚者，再按合约代码排序，
    结果与候选遍历顺序无关。主力缺省取换月表 `trading_day ≤ day` 的最后一条。
    """
    meta = store.load_contracts() if contracts is None else contracts
    main = main_contract if main_contract is not None else _main_from_rolls(store, product, trading_day)
    if not main:
        return None
    main_expiry = expiry_day(meta, main)
    pool = list(candidates) if candidates is not None else local_contracts(store, product, meta)
    best: tuple[float, int, str] | None = None
    for contract in pool:
        if str(contract) == main:
            continue
        expiry = expiry_day(meta, str(contract))
        if expiry is None:
            continue
        if main_expiry is not None and expiry <= main_expiry:
            continue
        bar = prev_day_daily(store, str(contract), trading_day)
        if bar is None:
            continue
        key = (bar[3], expiry, str(contract))
        if best is None or key > best:
            best = key
    return None if best is None else best[2]


def next_main_daily(
    product: str,
    trading_days: Sequence[int],
    store: KlineStore,
    *,
    contracts: Mapping[str, Mapping[str, Any]] | None = None,
) -> pd.DataFrame:
    """次主力日线（设计 §3.2、§3.10 第 4 条）：每个交易日取当日次主力合约自身的日线（真实价格）。

    次主力不一定出现在换月表中，候选取本地库中该品种的全部具体合约；某交易日次主力无日线时不产生行，
    调用方按缺失统计后写入数据报告。
    """
    meta = store.load_contracts() if contracts is None else contracts
    candidates = local_contracts(store, product, meta)
    cache: dict[str, pd.DataFrame] = {}
    rows: list[dict[str, Any]] = []
    for day in trading_days:
        contract = next_main(product, int(day), store, contracts=meta, candidates=candidates)
        if not contract:
            continue
        if contract not in cache:
            cache[contract] = store.load(contract, "1d")
        series = cache[contract]
        if series.empty:
            continue
        hit = series[series["trading_day"] == int(day)]
        if hit.empty:
            continue
        row = hit.iloc[-1]
        rows.append(
            {
                "trading_day": int(day),
                "contract": contract,
                "close": float(row["close"]),
                "volume": float(row["volume"]),
                "close_oi": float(row["close_oi"]),
            }
        )
    return pd.DataFrame(rows, columns=list(NEXT_MAIN_COLUMNS))


@dataclass(frozen=True)
class TermDecision:
    """期限结构过滤结果：`vetoed` 为真时拒绝信号，否则 `score_factor` 为 score 系数。"""

    ry: float | None
    mode: str
    vetoed: bool
    score_factor: float
    reason: str


FILTER_OFF = TermDecision(ry=None, mode="off", vetoed=False, score_factor=1.0, reason="not_used")


def decide(
    direction: int,
    ry: float | None,
    mode: str,
    theta_ry: float,
) -> TermDecision:
    """按方向与结构给出过滤决定（设计 §5.8）。

    `ry ≥ +θ_ry` 为现货升水结构 → 空头信号按 mode 处理；`ry ≤ −θ_ry` 为期货升水结构 → 多头信号按 mode 处理。
    `ry` 为 None（无法计算或流动性保护触发）时不过滤。
    """
    if mode not in MODES or mode == "off" or ry is None:
        return FILTER_OFF if ry is None or mode == "off" else TermDecision(ry, mode, False, 1.0, "not_used")
    if ry >= theta_ry and int(direction) < 0:
        blocked, reason = True, "spot_premium_short"
    elif ry <= -theta_ry and int(direction) > 0:
        blocked, reason = True, "futures_premium_long"
    else:
        return TermDecision(ry, mode, False, 1.0, "neutral")
    if mode == "veto":
        return TermDecision(ry, mode, True, 0.0, reason)
    return TermDecision(ry, mode, False, DAMP_FACTOR, reason)


def prev_day_close_and_volume(
    store: KlineStore,
    contract: str,
    trading_day: int,
) -> tuple[float | None, float | None]:
    """某具体合约在前一交易日及之前最后一根有成交日线的 (close, volume)（设计 §5.8）。"""
    series = store.load(contract, "1d")
    if series.empty:
        return None, None
    usable = series[(series["trading_day"] < int(trading_day)) & (series["volume"] > 0)]
    if usable.empty:
        return None, None
    row = usable.iloc[-1]
    return float(row["close"]), float(row["volume"])


def term_ry(
    store: KlineStore,
    main_contract: str,
    next_contract: str,
    trading_day: int,
    expiry: Mapping[str, int],
    cfg: TermCfg,
) -> tuple[float | None, str]:
    """按前一交易日日线复原期限结构（设计 §5.8），返回 (ry, 原因)。

    流动性保护触发、缺少价格或到期日时返回 (None, 原因)，调用方不做过滤。
    """
    main_close, main_volume = prev_day_close_and_volume(store, main_contract, trading_day)
    next_close, next_volume = prev_day_close_and_volume(store, next_contract, trading_day)
    if main_close is None or next_close is None:
        return None, "missing_price"
    if not liquidity_ok(main_volume, next_volume, cfg.min_next_volume_ratio):
        return None, "next_illiquid"
    main_expiry = expiry.get(main_contract)
    next_expiry = expiry.get(next_contract)
    if main_expiry is None or next_expiry is None:
        return None, "missing_expiry"
    days = expiry_days(main_expiry, next_expiry)
    ry = annualized_roll_yield(main_close, next_close, days)
    if ry is None:
        return None, "invalid_days"
    return ry, "ok"

