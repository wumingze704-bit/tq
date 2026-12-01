"""动态交易池：每日入池筛选、板块与相关性限额，输出 ACTIVE / WATCH / EXCLUDED。

设计 §4.1 候选品种池、§4.2 每日入池筛选、§4.3 板块与相关性限额。
全部为纯逻辑：不导入 tqsdk，保证金来源由 `MarginSource` 抽象注入（§4.2）。
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Iterable, Mapping, Sequence

import pandas as pd

from cta.config import Config, CostsConfig, ProductCfg

ACTIVE = "ACTIVE"
WATCH = "WATCH"
EXCLUDED = "EXCLUDED"
STATUSES = (ACTIVE, WATCH, EXCLUDED)

# 保证金来源标记（§4.2 表格）
MARGIN_SCENARIO = "scenario"
MARGIN_QUOTE = "quote_margin"
MARGIN_CONFIG = "config_rate"
MARGIN_MISSING = "missing"

PASS = "pass"


def _day_gap(start_day: int, end_day: int) -> int:
    """两个 YYYYMMDD 之间的自然日差（end − start）。"""
    start = date(start_day // 10000, start_day // 100 % 100, start_day % 100)
    end = date(end_day // 10000, end_day // 100 % 100, end_day % 100)
    return (end - start).days


@dataclass(frozen=True)
class DailySnapshot:
    """单品种在日终筛选时刻可得的全部输入（设计 §4.2 口径）。

    `daily_volumes` 为主连前 `liq_window_days` 个交易日日线成交量（按时间升序）；
    `atr_1h` 为复权 1H ATR(20)；`price` 为真实价格，用于保证金估算（不得用复权价）。
    `lock_exclude_days` 为规则 6 仍需剔除的交易日数（>0 即剔除）。
    """

    product: str
    main_contract: str | None = None
    expire_day: int | None = None
    daily_volumes: tuple[float, ...] = ()
    last_close_oi: float | None = None
    atr_1h: float = math.nan
    price_tick: float = math.nan
    multiplier: float = math.nan
    roundtrip_fee: float = 0.0
    open_min_limit: int = 1
    open_min_market: int = 1
    data_clean: bool = True
    lock_exclude_days: int = 0
    price: float | None = None

    def mean_volume(self, window: int) -> float:
        """前 `window` 个交易日日线成交量均值；样本为空为 NaN。"""
        if not self.daily_volumes:
            return math.nan
        tail = list(self.daily_volumes)[-int(window):]
        return float(sum(tail) / len(tail))


@dataclass(frozen=True)
class MarginEstimate:
    """单手保证金估算结果（设计 §4.2）。`source` 见 MARGIN_*，`warning` 非空时需告警。"""

    margin_per_lot: float
    source: str
    warning: str = ""

    @property
    def usable(self) -> bool:
        return not math.isnan(self.margin_per_lot) and self.margin_per_lot >= 0.0


class MarginSource(ABC):
    """单手保证金估算接口（设计 §4.2）。"""

    @abstractmethod
    def estimate(self, product: str, price: float, multiplier: float) -> MarginEstimate:
        """返回该品种按 `price`（真实价格）计算的单手保证金。"""


class BacktestMarginSource(MarginSource):
    """回测：真实价格 × 乘数 × broker_margin_rate × margin_markup（禁止复权价）。"""

    def __init__(self, costs: CostsConfig) -> None:
        self._costs = costs

    def estimate(self, product: str, price: float, multiplier: float) -> MarginEstimate:
        item = self._costs.products.get(product)
        rate = math.nan if item is None else float(item.broker_margin_rate)
        markup = float(self._costs.default.margin_markup)
        if math.isnan(rate) or math.isnan(markup):
            return MarginEstimate(math.nan, MARGIN_MISSING, f"{product} 缺少 broker_margin_rate")
        return MarginEstimate(price * multiplier * rate * markup, MARGIN_CONFIG)


class QuoteMarginSource(MarginSource):
    """回退：`quote.margin` 是每手保证金金额，不是比率（设计 §4.2 回退行）。"""

    def __init__(self, quote_margin: Callable[[str], float | None]) -> None:
        self._quote_margin = quote_margin

    def estimate(self, product: str, price: float, multiplier: float) -> MarginEstimate:
        value = self._quote_margin(product)
        if value is None or math.isnan(float(value)) or float(value) <= 0.0:
            return MarginEstimate(math.nan, MARGIN_MISSING, f"{product} quote.margin 不可用")
        return MarginEstimate(float(value), MARGIN_QUOTE)


class ScenarioMarginSource(MarginSource):
    """shadow/live：TqScenario 账户专属保证金率；失败回退并告警 WARN（设计 §4.2）。"""

    def __init__(
        self,
        scenario: Callable[[str, float], float | None],
        fallback: MarginSource,
        warn: Callable[[str], None] | None = None,
    ) -> None:
        self._scenario = scenario
        self._fallback = fallback
        self._warn = warn

    def estimate(self, product: str, price: float, multiplier: float) -> MarginEstimate:
        try:
            value = self._scenario(product, price)
        except Exception as exc:  # noqa: BLE001 - 查询失败一律回退
            value = None
            reason = f"{type(exc).__name__}: {exc}"
        else:
            reason = "返回空值"
        if value is not None and not math.isnan(float(value)) and float(value) > 0.0:
            return MarginEstimate(float(value), MARGIN_SCENARIO)
        fallback = self._fallback.estimate(product, price, multiplier)
        warning = f"WARN TqScenario 查询失败（{reason}），回退 {fallback.source}"
        if self._warn is not None:
            self._warn(warning)
        return MarginEstimate(fallback.margin_per_lot, fallback.source, warning)


@dataclass(frozen=True)
class ProductDecision:
    """单品种当日入池结论（设计 §4.2）：`rules` 记录每条规则的判定原因。"""

    product: str
    status: str
    rules: Mapping[str, str] = field(default_factory=dict)
    margin_est: float = math.nan
    margin_source: str = MARGIN_MISSING
    warning: str = ""

    @property
    def tradable(self) -> bool:
        return self.status == ACTIVE


def is_limit_locked(
    high: float,
    low: float,
    price_tick: float,
    upper_limit: float | None = None,
    lower_limit: float | None = None,
) -> bool:
    """封板判定（设计 §4.2 口径）：一根 1H 的 high == low 且该价与涨跌停价相差 ≤ 1 跳。"""
    if not (math.isfinite(high) and math.isfinite(low)) or high != low:
        return False
    for limit in (upper_limit, lower_limit):
        if limit is None or not math.isfinite(float(limit)):
            continue
        if abs(high - float(limit)) <= price_tick + 1e-9:
            return True
    return False


def next_lock_exclude_days(locked_today: bool, remaining: int, exclude_days: int) -> int:
    """规则 6 的剔除倒计时：当日封板则重置为 `exclude_days`，否则逐日递减到 0。"""
    if locked_today:
        return int(exclude_days)
    return max(0, int(remaining) - 1)


def evaluate_snapshot(
    snap: DailySnapshot,
    cfg: Config,
    margin: MarginSource,
    trading_day: int,
) -> ProductDecision:
    """按设计 §4.2 的 8 条规则判定单品种状态（EXCLUDED > WATCH > ACTIVE）。"""
    rules = cfg.universe.rules
    risk = cfg.settings.risk
    verdicts: dict[str, str] = {}
    excluded = False
    watch = False

    # 规则 1：主力合约可交易（非交割月前一个月，距最后交易日 > min_days_to_expiry 自然日）
    if snap.main_contract is None:
        verdicts["1_expiry"] = "no_main_contract"
        excluded = True
    elif snap.expire_day is None:
        verdicts["1_expiry"] = "missing_expiry"
        excluded = True
    else:
        gap = _day_gap(trading_day, snap.expire_day)
        if gap <= rules.min_days_to_expiry:
            verdicts["1_expiry"] = f"expires_in_{gap}d"
            excluded = True
        else:
            verdicts["1_expiry"] = PASS

    # 规则 2：单手保证金预估（真实价格，回测按 broker_margin_rate）
    price = snap.price
    if price is None or not math.isfinite(float(price)) or not math.isfinite(snap.multiplier):
        estimate = MarginEstimate(math.nan, MARGIN_MISSING, f"{snap.product} 缺少真实价格或乘数")
    else:
        estimate = margin.estimate(snap.product, float(price), float(snap.multiplier))
    if not estimate.usable:
        verdicts["2_margin"] = f"missing_margin({estimate.source})"
        excluded = True
    elif estimate.margin_per_lot > risk.per_lot_margin_cap:
        verdicts["2_margin"] = f"margin_{estimate.margin_per_lot:.0f}>cap_{risk.per_lot_margin_cap:.0f}"
        excluded = True
    else:
        verdicts["2_margin"] = PASS

    # 规则 3：流动性（20 日均成交量与持仓量）
    mean_volume = snap.mean_volume(rules.liq_window_days)
    close_oi = snap.last_close_oi
    if math.isnan(mean_volume) or close_oi is None or math.isnan(float(close_oi)):
        verdicts["3_liquidity"] = "missing_volume_or_oi"
        watch = True
    elif mean_volume >= rules.liq_active and float(close_oi) >= rules.liq_active:
        verdicts["3_liquidity"] = PASS
    elif mean_volume < rules.liq_exclude or float(close_oi) < rules.liq_exclude:
        verdicts["3_liquidity"] = f"below_exclude(vol_{mean_volume:.0f},oi_{float(close_oi):.0f})"
        excluded = True
    else:
        verdicts["3_liquidity"] = "watch_range"
        watch = True

    # 规则 4：风险可行性（2 × ATR + 2 跳）× 乘数 + roundtrip_fee ≤ pool_feasible_risk
    atr = float(snap.atr_1h)
    if math.isnan(atr) or math.isnan(snap.price_tick) or math.isnan(snap.multiplier):
        verdicts["4_feasibility"] = "missing_atr_or_tick"
        watch = True
    else:
        feasible = (
            (rules.feasible_atr_mult * atr + rules.feasible_slip_ticks * float(snap.price_tick))
            * float(snap.multiplier)
            + float(snap.roundtrip_fee)
        )
        if feasible > risk.pool_feasible_risk:
            verdicts["4_feasibility"] = f"risk_{feasible:.0f}>cap_{risk.pool_feasible_risk:.0f}"
            watch = True
        else:
            verdicts["4_feasibility"] = PASS

    # 规则 5：价格颗粒度 ATR / price_tick ≥ min_atr_ticks
    if math.isnan(atr) or math.isnan(snap.price_tick) or snap.price_tick <= 0:
        verdicts["5_granularity"] = "missing_atr_or_tick"
        watch = True
    elif atr / float(snap.price_tick) < rules.min_atr_ticks:
        verdicts["5_granularity"] = f"atr_ticks_{atr / float(snap.price_tick):.1f}<{rules.min_atr_ticks:.0f}"
        watch = True
    else:
        verdicts["5_granularity"] = PASS

    # 规则 6：极端行情（近 limit_lock_lookback_days 日有封板 → 剔除 limit_lock_exclude_days 日）
    if snap.lock_exclude_days > 0:
        verdicts["6_limit_lock"] = f"limit_lock_{snap.lock_exclude_days}d"
        excluded = True
    else:
        verdicts["6_limit_lock"] = PASS

    # 规则 7：数据完整（近 data_clean_days 日无缺口、无可疑跳变）
    if snap.data_clean:
        verdicts["7_data"] = PASS
    else:
        verdicts["7_data"] = "data_gap"
        watch = True

    # 规则 8：最小开仓手数 ≤ max_open_min_volume（回测视为通过）
    if (
        snap.open_min_limit > rules.max_open_min_volume
        or snap.open_min_market > rules.max_open_min_volume
    ):
        verdicts["8_min_volume"] = (
            f"min_limit_{snap.open_min_limit},min_market_{snap.open_min_market}"
        )
        excluded = True
    else:
        verdicts["8_min_volume"] = PASS

    status = EXCLUDED if excluded else (WATCH if watch else ACTIVE)
    return ProductDecision(
        product=snap.product,
        status=status,
        rules=verdicts,
        margin_est=estimate.margin_per_lot,
        margin_source=estimate.source,
        warning=estimate.warning,
    )


def cluster_map(
    products: Mapping[str, ProductCfg],
    merged: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """品种 → 相关性簇（设计 §4.1 默认簇，§4.3 月度复核结果可覆盖）。"""
    out = {name: cfg.cluster for name, cfg in products.items()}
    if merged:
        for name, cluster in merged.items():
            if name in out:
                out[name] = cluster
    return out


def check_group_limits(
    product: str,
    direction: int,
    held: Sequence[tuple[str, int]],
    products: Mapping[str, ProductCfg],
    merged: Mapping[str, str] | None = None,
) -> tuple[bool, str]:
    """板块与相关性限额（设计 §4.3）：簇 ≤ 1、板块 ≤ 2、板块同向 ≤ 2 且不同簇。"""
    cfg = products.get(product)
    if cfg is None:
        return False, "unknown_product"
    clusters = cluster_map(products, merged)
    cluster = clusters[product]
    for other, _ in held:
        if other == product:
            return False, f"product_held:{other}"
        if clusters.get(other) == cluster:
            return False, f"cluster_limit:{other}"
    sector_held = [(other, other_dir) for other, other_dir in held
                   if (products.get(other) is not None and products[other].sector == cfg.sector)]
    if len(sector_held) >= 2:
        return False, "sector_limit"
    same_direction = [other for other, other_dir in sector_held if int(other_dir) == int(direction)]
    if len(same_direction) >= 2:
        return False, "sector_direction_limit"
    return True, PASS


def correlation_clusters(
    returns: pd.DataFrame | Mapping[str, Sequence[float]],
    *,
    window: int = 60,
    threshold: float = 0.7,
) -> dict[str, str]:
    """月度相关性复核（设计 §4.3）：60 日日收益相关 > `threshold` 的品种并入同一簇。

    簇名取该簇内按名称排序的第一个品种，便于回测按时点滚动复算。
    """
    frame = returns if isinstance(returns, pd.DataFrame) else pd.DataFrame(
        {name: pd.Series(list(values), dtype="float64") for name, values in returns.items()}
    )
    if frame.empty:
        return {}
    tail = frame.tail(int(window))
    names = [str(column) for column in tail.columns]
    parent = {name: name for name in names}

    def find(name: str) -> str:
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    def union(left: str, right: str) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[max(left_root, right_root)] = min(left_root, right_root)

    if len(names) > 1:
        corr = tail.corr()
        for i, left in enumerate(names):
            for right in names[i + 1:]:
                value = corr.loc[left, right]
                if pd.notna(value) and float(value) > float(threshold):
                    union(left, right)
    groups: dict[str, list[str]] = {}
    for name in names:
        groups.setdefault(find(name), []).append(name)
    return {name: min(groups[find(name)]) for name in names}


class UniverseFilter:
    """每日入池筛选（设计 §4.2）：日终计算，结果作用于下一交易日。"""

    def __init__(self, cfg: Config, margin: MarginSource) -> None:
        self._cfg = cfg
        self._margin = margin
        self._decisions: dict[str, ProductDecision] = {}
        self.effective_day: int = 0

    @property
    def decisions(self) -> dict[str, ProductDecision]:
        return dict(self._decisions)

    def evaluate(
        self, trading_day: int, snapshots: Mapping[str, DailySnapshot]
    ) -> dict[str, ProductDecision]:
        """用当日可得数据重算全部品种，返回并保存结论。"""
        decisions = {
            name: evaluate_snapshot(snap, self._cfg, self._margin, trading_day)
            for name, snap in snapshots.items()
        }
        self._decisions = decisions
        self.effective_day = int(trading_day)
        return decisions

    def status(self, product: str) -> str:
        decision = self._decisions.get(product)
        return decision.status if decision is not None else EXCLUDED

    def tradable(self, product: str) -> bool:
        return self.status(product) == ACTIVE

    def active_products(self) -> tuple[str, ...]:
        return tuple(name for name, decision in self._decisions.items() if decision.tradable)

    def warnings(self) -> tuple[str, ...]:
        return tuple(d.warning for d in self._decisions.values() if d.warning)


