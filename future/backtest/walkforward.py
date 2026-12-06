"""Walk-Forward 滚动样本外、参数扰动与跨环境统计（设计 §7.4 第 2~6 条）。

每折：样本内 24 个月 → 样本外 6 个月，步长 6 个月；样本内按目标函数在保守/正常/激进三档中选择尺度，
样本外只读该折样本外结束日及之前的数据；拼接全部样本外净值后评估。一次 `--scale auto` 的运行比较了
3 个尺度，计 3 次试验（设计 §7.4 第 2 条）。
"""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

from backtest.costs import objective
from backtest.metrics import build_metrics
from cta.clock import TradingCalendar
from cta.data.roll import RollMap

#: 设计 §7.4 第 2 条：样本内 24 个月、样本外 6 个月、步长 6 个月。
IS_MONTHS = 24
OOS_MONTHS = 6
STEP_MONTHS = 6

#: D-63：样本内运行只需在 `is_start` 之前保留预热窗口，不必从数据起点重放整段历史。
#: 设计 §7.1 的预热要求为 1H 300 根（≈50–100 个交易日）、1D 120 个交易日、H4 200 根；
#: 取 120 个交易日 + 10 个交易日缓冲。样本外运行仍从数据起点预热（设计 §7.1、§6.6）。
IS_WARMUP_TRADING_DAYS = 130


def warmup_start(day: int, calendar, days: int = IS_WARMUP_TRADING_DAYS) -> int:
    """`day` 之前第 `days` 个交易日（不足时返回日历最早交易日），用作样本内运行的 `history_start`。"""
    current = int(day)
    try:
        days_value = calendar.days
        if callable(days_value):
            days_value = days_value()
        earliest = int(days_value[0])
    except (AttributeError, IndexError, TypeError):
        earliest = None
    for _ in range(max(int(days), 0)):
        try:
            previous = int(calendar.prev_trading_day(current))
        except (ValueError, KeyError):
            if earliest is not None:
                current = min(current, earliest)
            break
        if previous >= current:
            current = min(current, earliest) if earliest is not None else current
            break
        current = previous
    return current

#: 设计 §7.4 第 3 条：只允许三档预设尺度。
SCALES: tuple[str, ...] = ("conservative", "normal", "aggressive")

#: 设计 §7.4 第 3 条：扰动幅度 ±20%。
PERTURB = 0.2

#: 设计 §7.2 目标函数：单策略全池样本内交易笔数低于该值时 `penalty_trades = 0.5`。
PENALTY_TRADES_MIN = 100


@dataclass(frozen=True)
class Fold:
    """一个 Walk-Forward 折（日期均为 YYYYMMDD）。"""

    index: int
    is_start: int
    is_end: int
    oos_start: int
    oos_end: int


def month_add(day: int, months: int) -> int:
    """`YYYYMMDD` 加若干个月，返回该月 1 日（YYYYMMDD）。"""
    year, month = divmod(int(day) // 100, 100)
    total = year * 12 + (month - 1) + int(months)
    return (total // 12) * 10000 + (total % 12 + 1) * 100 + 1


def make_folds(
    trading_days: Sequence[int],
    *,
    is_months: int = IS_MONTHS,
    oos_months: int = OOS_MONTHS,
    step_months: int = STEP_MONTHS,
) -> list[Fold]:
    """按交易日序列切分折：样本内与样本外不重叠、步长固定（设计 §7.4 第 2 条）。"""
    days = sorted({int(day) for day in trading_days})
    if len(days) < 2:
        return []
    folds: list[Fold] = []
    anchor = days[0]
    index = 0
    while True:
        is_from = anchor
        is_before = month_add(anchor, is_months)
        oos_before = month_add(anchor, is_months + oos_months)
        is_days = [day for day in days if is_from <= day < is_before]
        oos_days = [day for day in days if is_before <= day < oos_before]
        if len(is_days) < 2 or len(oos_days) < 2:
            break
        folds.append(Fold(index, is_days[0], is_days[-1], oos_days[0], oos_days[-1]))
        index += 1
        anchor = month_add(anchor, step_months)
        if month_add(anchor, is_months + oos_months) > days[-1]:
            break
    return folds


def perturb_value(value: float | int, direction: float, *, is_int: bool) -> float | int:
    """参数扰动 ±20%；整数参数四舍五入且至少变化 1，下限为 1（设计 §7.4 第 3 条）。"""
    raw = float(value) * (1.0 + float(direction))
    if not is_int:
        return float(raw)
    candidate = int(round(raw))
    if candidate == int(value):
        candidate = int(value) + (1 if direction > 0 else -1)
    return max(1, candidate)


def perturb_direction(sign: str | float) -> float:
    """解析 `+0.2` / `-0.2` / `+` / `-` 形式的方向（只能是 ±20%）。"""
    if isinstance(sign, (int, float)):
        value = float(sign)
    else:
        text = str(sign).strip()
        if text in {"+", "-"}:
            return PERTURB if text == "+" else -PERTURB
        value = float(text)
    if value == 0.0 or abs(value) > PERTURB + 1e-12:
        raise ValueError(f"扰动幅度只允许 ±{PERTURB:.0%}，实际 {value}")
    return value


def sensitivity(base: float, perturbed: Sequence[float]) -> float:
    """`sensitivity = max over 参数 × {+20%, −20%} of max(0, (Calmar_base − Calmar_pert)/|Calmar_base|)`。"""
    if base is None or not math.isfinite(float(base)) or float(base) == 0.0:
        return 0.0
    drops = [max(0.0, (float(base) - float(value)) / abs(float(base))) for value in perturbed]
    return float(max(drops)) if drops else 0.0


def trend_share(regimes: Mapping[str, Mapping[int, str]]) -> dict[int, float]:
    """每个自然年 `trend_share` = (品种, 交易日) 中 Regime ≠ FLAT 的占比（设计 §7.4 第 6 条）。"""
    totals: dict[int, int] = {}
    trends: dict[int, int] = {}
    for labels in regimes.values():
        for day, label in labels.items():
            year = int(day) // 10000
            totals[year] = totals.get(year, 0) + 1
            if str(label) != "FLAT":
                trends[year] = trends.get(year, 0) + 1
    return {year: trends.get(year, 0) / count for year, count in sorted(totals.items()) if count}


def classify_years(shares: Mapping[int, float]) -> dict[int, str]:
    """`trend_share ≥ 各年中位数` 为趋势年，否则为震荡年（设计 §7.4 第 6 条）。"""
    if not shares:
        return {}
    values = sorted(float(value) for value in shares.values())
    middle = len(values) // 2
    median = values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2.0
    return {int(year): ("trend" if float(value) >= median else "range") for year, value in shares.items()}


def pick_scale(is_calmar: Mapping[str, float], *, trades: int, sensitivity_value: float) -> str:
    """样本内按目标函数选尺度：`Calmar × (1 − sensitivity) − penalty`（设计 §7.2、§7.4）。

    只在本次实际比较过的尺度中选择；某尺度 Calmar 缺失（无交易）时视为最差，全部缺失时回退 `normal`。
    """
    available = [scale for scale in SCALES if scale in is_calmar]
    if not available:
        return "normal"
    best: str | None = None
    best_score = -math.inf
    for scale in available:
        calmar = is_calmar.get(scale)
        value = float(calmar) if calmar is not None else math.nan
        score = -math.inf if value != value else objective(value, sensitivity_value, trades)
        if best is None or score > best_score:
            best, best_score = scale, float(score)
    return best or "normal"


def stitch_equity(folds: Sequence[Mapping[str, object]]) -> list[dict]:
    """把各折样本外净值按折收益复利拼接（设计 §7.4 第 2 条「拼接全部样本外区间评估」）。

    每折的 `nav` 是折内单位净值（已按定投的净值单位记账，折首为 1.0）；折间用折末净值作为增长因子
    复利，折界不重置净值、不产生假回撤。峰谷与回撤按拼接后的净值曲线重算（D-16）。
    """
    out: list[dict] = []
    growth = 1.0
    peak = 0.0
    for fold in folds:
        rows = list(fold.get("equity_daily", []))  # type: ignore[arg-type]
        if not rows:
            continue
        first = float(rows[0].get("nav", 1.0) or 1.0)
        base_nav = first if first > 0.0 else 1.0
        last = base_nav
        for row in rows:
            item = dict(row)
            value = float(row.get("nav", 1.0) or 0.0)
            item["nav"] = growth * value
            item["fold"] = int(fold.get("index", 0))  # type: ignore[arg-type]
            peak = max(peak, float(item["nav"]))
            item["peak_nav"] = peak
            item["dd"] = 0.0 if peak <= 0.0 else max(0.0, 1.0 - float(item["nav"]) / peak)
            out.append(item)
            last = value
        growth *= last / base_nav
    return out


def _git_commit() -> str:
    """当前代码提交（缓存键的一部分，设计 §7.10 P12）。"""
    try:
        root = Path(__file__).resolve().parents[1]
        out = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=15, check=False,
        )
        return out.stdout.strip()
    except Exception:  # noqa: BLE001 - 取不到提交不影响回测
        return ""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compute_cache_key(cfg, store, products: Sequence[str] = ()) -> str:
    """缓存键 = 代码提交 + 配置哈希 + 数据清单（日历、合约元数据、换月表）哈希（设计 §7.10 P12）。"""
    digest = hashlib.sha256()
    digest.update(_git_commit().encode("utf-8"))
    digest.update(repr(cfg).encode("utf-8", "replace"))
    if store is not None:
        paths = [getattr(store, "calendar_path", None), getattr(store, "contracts_path", None)]
        paths += [store.rolls_path(product) for product in sorted(products)]
        for path in paths:
            if path is None or not Path(path).is_file():
                continue
            digest.update(Path(path).name.encode("utf-8"))
            digest.update(_sha256_file(Path(path)).encode("utf-8"))
    return digest.hexdigest()


def fold_cache_key(
    cfg, store, products: Sequence[str] = (), is_warmup_days: int = IS_WARMUP_TRADING_DAYS
) -> str:
    """fold / 样本外缓存键：`compute_cache_key` + 样本内预热天数（设计 §7.10 P12，D-63）。

    写折文件（`execute_walkforward`）与计算 S7 的期望键（`backtest.run`）必须共用本函数，
    否则两者口径不同会让每次 wf 运行的 S7 误判为「缓存不一致」（D-65）。
    """
    base = compute_cache_key(cfg, store, products)
    return hashlib.sha256(f"{base}:is_warm={int(is_warmup_days)}".encode("utf-8")).hexdigest()


def execute_walkforward(
    cfg,
    store,
    factory,
    *,
    cost,
    folds: Sequence[Fold],
    scales: Sequence[str] = SCALES,
    out_dir=None,
    resume: bool = True,
    no_universe: bool = False,
    fixed_scales: Mapping[int, str] | None = None,
    products: Sequence[str] | None = None,
    cache_key: str | None = None,
    calendar=None,
    is_warmup_days: int = IS_WARMUP_TRADING_DAYS,
) -> dict:
    """样本内每折每尺度独立运行选尺度；样本外整段连续运行一次、折边界只切换尺度（设计 §7.1、§7.4 第 2 条）。

    缓存键 = 代码提交 + 配置哈希 + 数据清单哈希；任一不同即重算（设计 §7.10 P12）。
    结果写入 `out_dir/folds/`（逐折样本内选择）与 `out_dir/folds/oos.json`（连续样本外），支持续跑。

    D-59：本次 wf 的全部样本内 run 与样本外 run 共享同一个 `RollMap`，具体合约 CSV 只读一次
    （原先每个 run 各自冷启动、36 次重读 72 品种全部历史合约，单轮 wf 无法在作业上限内完成）。
    """
    from backtest.engine import run_backtest

    ordered = list(folds)
    # D-60：共享 RollMap 的原始读取上限 = 本次 wf 的最大 data_end（最后一折样本外终点 = 研究结束日），
    # 各 run 的计算仍按各自 `data_end` 切片，绝不读取越过研究区间的原始行（§3.5 第 8 条、S6）。
    shared_roll = RollMap(store, read_end=max((int(f.oos_end) for f in ordered), default=None))
    fold_dir = None if out_dir is None else Path(out_dir) / "folds"
    if fold_dir is not None:
        fold_dir.mkdir(parents=True, exist_ok=True)
    if cache_key is None:
        # D-63：默认缓存键把预热窗口计入哈希，避免调整窗口后复用旧折结果。
        key = fold_cache_key(cfg, store, products or (), is_warmup_days)
    else:
        # 调用方显式给出缓存键时原样使用（审查 X7 的契约：fold 结果的 cache_key 必须等于该键）。
        key = str(cache_key)
    if calendar is None and store is not None:
        calendar = TradingCalendar.load(store.calendar_path)
    decisions: list[str] = []
    is_records: list[dict] = []
    is_trades_by_fold: dict[str, dict[str, int]] = {}

    for fold in ordered:
        cache = None if fold_dir is None else fold_dir / f"fold_{fold.index}.json"
        cached = None
        if cache is not None and resume and cache.is_file():
            cached = json.loads(cache.read_text(encoding="utf-8"))
            if str(cached.get("cache_key", "")) != key:
                cached = None
        fixed = None if fixed_scales is None else fixed_scales.get(fold.index)
        if cached is not None:
            decisions.append(str(cached.get("selected_scale") or "normal"))
            is_records.append(
                {
                    "is_calmar": dict(cached.get("is_calmar") or {}),
                    "is_trades": int(cached.get("is_trades") or 0),
                }
            )
            is_trades_by_fold[str(fold.index)] = {
                str(name): int(value)
                for name, value in (cached.get("is_trades_by_scale") or {}).items()
            }
            continue
        is_calmar: dict[str, float] = {}
        is_trades = 0
        trades_by_scale: dict[str, int] = {}
        if fixed is None:
            for scale in scales:
                result = run_backtest(
                    cfg,
                    store,
                    factory(scale),
                    cost=cost,
                    data_end=fold.is_end,
                    # D-63：只重放预热窗口 + 样本内区间，不再从数据起点重放（设计 §7.1）。
                    history_start=(
                        None
                        if calendar is None
                        else warmup_start(fold.is_start, calendar, is_warmup_days)
                    ),
                    trade_start=fold.is_start,
                    no_universe=no_universe,
                    roll=shared_roll,
                )
                metrics = build_metrics(result.trades, result.equity_daily, cfg=cfg, stats=result.stats)
                summary = metrics["summary"]
                is_calmar[scale] = float(summary["calmar"]) if summary["calmar"] is not None else math.nan
                trades_by_scale[scale] = int(summary["trades"] or 0)
                is_trades = max(is_trades, int(summary["trades"] or 0))
            chosen = pick_scale(is_calmar, trades=is_trades, sensitivity_value=0.0)
        else:
            # 诊断沿用固定逐折尺度时不重新选择，直接进入连续样本外运行（设计 §7.4 第 2 条）。
            chosen = str(fixed)
        decisions.append(chosen)
        is_records.append({"is_calmar": is_calmar, "is_trades": is_trades})
        is_trades_by_fold[str(fold.index)] = trades_by_scale
        if cache is not None:
            cache.write_text(
                json.dumps(
                    {
                        "cache_key": key,
                        "index": fold.index,
                        "is_calmar": {name: (None if value != value else value) for name, value in is_calmar.items()},
                        "is_trades": is_trades,
                        "is_trades_by_scale": trades_by_scale,
                        "selected_scale": chosen,
                    },
                    ensure_ascii=False,
                    default=float,
                ),
                encoding="utf-8",
            )
    oos_cache = None if fold_dir is None else fold_dir / "oos.json"
    saved = None
    if oos_cache is not None and resume and oos_cache.is_file():
        body = json.loads(oos_cache.read_text(encoding="utf-8"))
        if str(body.get("cache_key", "")) == key and body.get("fold_scales") is not None:
            saved = body
    if saved is None:
        first_scale = decisions[0] if decisions else "normal"
        scale_plan = {int(fold.oos_start): decisions[index] for index, fold in enumerate(ordered)}
        oos = run_backtest(
            cfg,
            store,
            factory(first_scale),
            cost=cost,
            data_end=ordered[-1].oos_end if ordered else 0,
            trade_start=ordered[0].oos_start if ordered else 0,
            scale_plan=scale_plan,
            no_universe=no_universe,
            roll=shared_roll,
        )
        body = {
            "cache_key": key,
            "fold_scales": {str(fold.index): decisions[index] for index, fold in enumerate(ordered)},
            "equity_daily": oos.equity_daily,
            "trades": oos.trades,
            "stats": oos.stats,
        }
        if oos_cache is not None:
            oos_cache.write_text(json.dumps(body, ensure_ascii=False, default=float), encoding="utf-8")
    fold_scales = {int(index): str(scale) for index, scale in (body.get("fold_scales") or {}).items()}
    equity_all = list(body.get("equity_daily") or [])
    trades_all = list(body.get("trades") or [])
    stats = dict(body.get("stats") or {})

    records: list[dict] = []
    for index, fold in enumerate(ordered):
        equity = [
            row
            for row in equity_all
            if int(fold.oos_start) <= int(row.get("trading_day", 0)) <= int(fold.oos_end)
        ]
        trades = [
            trade
            for trade in trades_all
            if int(fold.oos_start) <= int(trade.get("entry_trading_day", 0)) <= int(fold.oos_end)
        ]
        records.append(
            {
                "index": fold.index,
                "is_start": fold.is_start,
                "is_end": fold.is_end,
                "oos_start": fold.oos_start,
                "oos_end": fold.oos_end,
                "is_calmar": {
                    name: (None if value != value else value)
                    for name, value in is_records[index]["is_calmar"].items()
                },
                "is_trades": is_records[index]["is_trades"],
                "selected_scale": fold_scales.get(
                    fold.index, decisions[index] if index < len(decisions) else "normal"
                ),
                "equity_daily": equity,
                "trades": trades,
                "stats": {},
            }
        )
    tagged: list[dict] = []
    for trade in trades_all:
        row = dict(trade)
        day = int(row.get("entry_trading_day", 0))
        label = "UNKNOWN"
        for fold in ordered:
            if int(fold.oos_start) <= day <= int(fold.oos_end):
                label = str(fold.index)
                break
        row.setdefault("fold", label)
        tagged.append(row)
    penalty_folds = sum(
        1
        for counts in is_trades_by_fold.values()
        if max(counts.values(), default=0) < PENALTY_TRADES_MIN
    )
    stats = dict(stats)
    stats["is_trades_by_fold"] = is_trades_by_fold
    stats["penalty_folds"] = int(penalty_folds)
    return {
        "folds": records,
        "equity_daily": equity_all,
        "trades": tagged,
        "stats": stats,
        "trials": len(scales),
        "selected_scale": records[-1]["selected_scale"] if records else "",
        "is_trades_by_fold": is_trades_by_fold,
        "penalty_folds": int(penalty_folds),
        "metrics": build_metrics(tagged, equity_all, cfg=cfg, stats=stats),
    }


