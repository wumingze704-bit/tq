"""绩效指标与分组统计，输出 metrics.json 的 summary、groups、meta 三段结构。

设计 §7.3 绩效指标：`summary` 的键固定为 `cagr, max_dd, calmar, sharpe, pf, win_rate, payoff,
trades, cost_ratio, exp_r, gap_over_1r, entry_abandon`，`groups` 按策略、品种、板块、年度、Regime
分组，键相同。全部由 `runs/` 原始输出计算，本模块不做任何预测或估算。
"""

from __future__ import annotations

import math
from typing import Iterable, Mapping, Sequence

import numpy as np

from cta.config import Config

#: `summary` 与每个分组的键（设计 §7.3）。
SUMMARY_KEYS: tuple[str, ...] = (
    "cagr",
    "max_dd",
    "calmar",
    "sharpe",
    "pf",
    "win_rate",
    "payoff",
    "trades",
    "cost_ratio",
    "exp_r",
    "gap_over_1r",
    "entry_abandon",
)

#: 分组维度（设计 §7.3「分解」）。
GROUP_DIMS: tuple[str, ...] = ("strategy", "product", "sector", "year", "regime", "fold")

#: 年化常数：日频（§7.3 风险调整行）。
PERIODS_PER_YEAR = 252


def _finite(value: float) -> float | None:
    """非有限值写成 null，避免 JSON 中出现 Infinity/NaN。"""
    number = float(value)
    return number if math.isfinite(number) else None


def max_drawdown(nav: Sequence[float]) -> tuple[float, int]:
    """最大回撤与回撤持续期（交易日数，按净值峰值回撤计算，规则页 C6）。"""
    peak = -math.inf
    worst = 0.0
    longest = 0
    current = 0
    for value in nav:
        number = float(value)
        peak = max(peak, number)
        drawdown = 0.0 if peak <= 0 else max(0.0, 1.0 - number / peak)
        if drawdown > 0.0:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
        worst = max(worst, drawdown)
    return worst, longest


def cagr(nav: Sequence[float], periods: int = PERIODS_PER_YEAR) -> float:
    """净值年化：`nav_last ** (periods / 交易日数) − 1`。"""
    values = [float(value) for value in nav if float(value) > 0.0]
    if len(values) < 2:
        return 0.0
    days = len(values) - 1
    return float(values[-1] ** (periods / days) - 1.0)


def sharpe(nav: Sequence[float], periods: int = PERIODS_PER_YEAR) -> float:
    """Sharpe（日频，√252 年化，设计 §7.3）。"""
    values = np.asarray([float(value) for value in nav], dtype=float)
    if values.size < 3:
        return 0.0
    returns = np.diff(values) / values[:-1]
    std = float(np.std(returns, ddof=1))
    if not math.isfinite(std) or std <= 0.0:
        return 0.0
    return float(np.mean(returns) / std * math.sqrt(periods))


def _trade_summary(trades: Sequence[Mapping[str, object]], entry_abandon: int = 0) -> dict:
    """一组交易的胜率、盈亏比、PF、期望 R 与成本占比（设计 §7.3）。"""
    count = len(trades)
    pnl = [float(item.get("pnl", 0.0)) for item in trades]
    wins = [value for value in pnl if value > 0.0]
    losses = [value for value in pnl if value <= 0.0]
    gross_profit = float(sum(wins))
    gross_loss = float(-sum(losses))
    fees = float(sum(float(item.get("commission", 0.0)) for item in trades))
    avg_win = gross_profit / len(wins) if wins else 0.0
    avg_loss = gross_loss / len(losses) if losses else 0.0
    return {
        "pf": _finite(gross_profit / gross_loss) if gross_loss > 0 else None,
        "win_rate": _finite(len(wins) / count) if count else None,
        "payoff": _finite(avg_win / avg_loss) if avg_loss > 0 else None,
        "trades": count,
        "cost_ratio": _finite(fees / gross_profit) if gross_profit > 0 else None,
        "exp_r": _finite(
            float(sum(float(item.get("r_multiple", 0.0)) for item in trades)) / count
        )
        if count
        else None,
        "gap_over_1r": int(sum(1 for item in trades if item.get("gap_over_1r"))),
        "entry_abandon": int(entry_abandon),
    }


def _group(trades: Iterable[Mapping[str, object]], key: str) -> dict[str, dict]:
    buckets: dict[str, list] = {}
    for item in trades:
        buckets.setdefault(str(item.get(key, "UNKNOWN")), []).append(item)
    return {name: _trade_summary(items) for name, items in sorted(buckets.items())}


def build_metrics(
    trades: Sequence[Mapping[str, object]],
    equity_daily: Sequence[Mapping[str, object]],
    *,
    cfg: Config | None = None,
    meta: Mapping[str, object] | None = None,
    stats: Mapping[str, object] | None = None,
    title: str = "",
) -> dict:
    """组装 `{"summary", "groups", "meta"}`（设计 §7.3 结构固定）。"""
    nav = [float(item["nav"]) for item in equity_daily if "nav" in item]
    drawdown, duration = max_drawdown(nav)
    growth = cagr(nav)
    abandon = int((stats or {}).get("entry_abandon", 0))
    summary = {
        "cagr": _finite(growth),
        "max_dd": _finite(drawdown),
        "calmar": _finite(growth / drawdown) if drawdown > 0 else None,
        "sharpe": _finite(sharpe(nav)),
        "max_dd_days": int(duration),
        **_trade_summary(trades, abandon),
    }
    sectors: dict[str, str] = {}
    if cfg is not None:
        sectors = {name: item.sector for name, item in cfg.universe.products.items()}
    enriched = []
    for item in trades:
        row = dict(item)
        row.setdefault("sector", sectors.get(str(item.get("product")), "UNKNOWN"))
        row.setdefault("year", str(item.get("entry_trading_day", 0))[:4])
        row.setdefault("regime", "UNKNOWN")
        enriched.append(row)
    groups = {dim: _group(enriched, dim) for dim in GROUP_DIMS}
    body_meta = dict(meta or {})
    body_meta.setdefault("title", title)
    body_meta.setdefault("trades", len(trades))
    body_meta.setdefault("days", len(nav))
    body_meta.setdefault("equity_start", float(nav[0]) if nav else None)
    body_meta.setdefault("equity_end", float(nav[-1]) if nav else None)
    # 设计 §7.3：`meta` 另含 `flatten_events`、`scale_usage`、`is_trades_by_fold`、`penalty_folds`。
    if stats:
        defaults = {
            "flatten_events": list(stats.get("flatten_events") or []),
            "scale_usage": dict(stats.get("scale_usage") or {}),
            "scale_usage_time": dict(stats.get("scale_usage_time") or {}),
            "is_trades_by_fold": dict(stats.get("is_trades_by_fold") or {}),
            "penalty_folds": int(stats.get("penalty_folds", 0) or 0),
        }
        for key, value in defaults.items():
            body_meta.setdefault(key, value)
    return {"summary": summary, "groups": groups, "meta": body_meta}

