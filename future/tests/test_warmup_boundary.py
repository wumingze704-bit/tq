"""预热与样本边界（设计 §7.1；规则页 Q2；修复 D-GEN1）。

覆盖：切片等价（trading_day 取 3 个起点）、预热充分（样本外第一根指标非 NaN）、
新品种自然加入且不缩短研究窗口、trade_start 之前信号丢弃且不计净值，以及
"故意按 trade_start 截断输入会失败" 的回归对照（证明测试有效）。
"""

from __future__ import annotations

import math
from pathlib import Path

import pandas as pd

from backtest.costs import CostModel
from backtest.engine import BacktestEngine
from cta.config import load_research
from cta.models import Bar, Signal
from cta.strategies.base import Strategy, StrategyContext, entry_signal
from tests.test_engine import (
    OLD,
    PRODUCT,
    bars_frame,
    day_int,
    make_store,
    rolls_frame,
    trading_days,
)

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")


class AlwaysLong(Strategy):
    """每根已结算 1H 都发出 ENTRY 的哑策略（信号不受持仓影响，用于切片等价比较）。"""

    name = "AL"
    PRODUCTS = (PRODUCT,)

    def __init__(self, cfg, scale: str = "normal") -> None:
        super().__init__(cfg, scale)

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": 60, "1d": 60}

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        atr = ctx.atr(bar.product, "1h")
        if atr != atr or atr <= 0:
            return []
        return [
            entry_signal(
                strategy=self.name,
                scale=self.scale,
                product=bar.product,
                period="1h",
                direction=1,
                bar_datetime=bar.datetime,
                ref_price=float(bar.close),
                atr=float(atr),
                stop_price=float(bar.close) - float(atr),
                reason="AL_ENTRY",
            )
        ]


def build_engine(store, days_int, *, trade_start=None, history_start=None, strategies=None):
    return BacktestEngine(
        CFG,
        store,
        strategies if strategies is not None else [AlwaysLong(CFG)],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        history_start=history_start,
        trade_start=trade_start,
        no_universe=True,
    )


def _signal_rows(items, start=None):
    rows = []
    for item in items:
        if start is not None and int(item["trading_day"]) < int(start):
            continue
        rows.append(
            (item["strategy"], item["product"], item["bar_datetime"], item["kind"], item["direction"])
        )
    return rows


def test_slice_equivalence_for_three_trade_starts(tmp_path: Path) -> None:
    """`[history, e]` 全程与 `trade_start = s` 的运行在 `[s, e]` 内仲裁前信号逐条相同（设计 §7.1）。"""
    days = trading_days(count=30)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))

    full = build_engine(store, days_int)
    full.run()
    assert full.signals_log  # 哑策略确实产生了信号

    for start in (days_int[10], days_int[15], days_int[20]):
        sliced = build_engine(store, days_int, trade_start=start)
        sliced.run()
        assert _signal_rows(sliced.signals_log, start) == _signal_rows(full.signals_log, start)


def test_warmup_is_sufficient_at_trade_start(tmp_path: Path) -> None:
    """样本外第一根：ATR 与 Regime 均已有效（预热历史只由数据决定，设计 §7.1）。"""
    days = trading_days(count=160)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    start = days_int[120]
    engine = build_engine(store, days_int, trade_start=start)
    result = engine.run()

    assert result.equity_daily and int(result.equity_daily[0]["trading_day"]) == start
    mask = engine._frames[PRODUCT]["trading_day"] == start
    index = engine._index_of[PRODUCT][int(engine._frames[PRODUCT].loc[mask, "datetime"].iloc[0])]
    assert math.isfinite(float(engine._frames[PRODUCT]["atr"].iloc[index]))
    assert math.isfinite(float(engine._frames[PRODUCT]["vol_ratio"].iloc[index]))
    assert engine._regime[(PRODUCT, 0.4)].get(start) is not None
    assert engine._warmup_day[PRODUCT] < start


def test_new_product_does_not_shorten_research_window(tmp_path: Path) -> None:
    """新上市品种从自身可交易起点加入，研究窗口仍按 trade_start 固定（设计 §7.1、§3.10 第 6 条）。"""
    days = trading_days(count=160)
    days_int = [day_int(day) for day in days]
    late_days = days[60:]
    late_int = [day_int(day) for day in late_days]
    frame = bars_frame(days, OLD)
    other = "DCE.m2701"
    late = bars_frame(late_days, other)
    common = {"price_tick": 1.0, "volume_multiple": 10.0, "commission": 1.5,
              "margin": 3000.0, "pre_settlement": 3000.0, "expire_datetime": "2027-01-15"}
    store = make_store(
        tmp_path,
        {OLD: frame, other: late},
        rolls_frame(days),
        contracts={OLD: dict(common), other: dict(common)},
    )
    store.save_rolls("m", pd.DataFrame({"trading_day": late_int, "contract": other}))
    start = days_int[120]
    engine = BacktestEngine(
        CFG,
        store,
        [AlwaysLong(CFG)],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        trade_start=start,
        no_universe=True,
        products=[PRODUCT, "m"],
    )
    result = engine.run()

    assert int(result.equity_daily[0]["trading_day"]) == start
    assert engine._warmup_day["m"] >= late_int[0]
    assert min(int(row["trading_day"]) for row in result.equity_daily) == start


def test_pre_trade_signals_dropped_and_no_nav(tmp_path: Path) -> None:
    """trade_start 之前信号计入漏斗 PRE_TRADE，不持仓、不计净值（设计 §7.1）。"""
    days = trading_days(count=30)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    start = days_int[20]
    engine = build_engine(store, days_int, trade_start=start)
    result = engine.run()

    assert int(engine.stats["pre_trade"]) > 0
    assert all(int(trade["entry_trading_day"]) >= start for trade in result.trades)
    assert all(int(row["trading_day"]) >= start for row in result.equity_daily)
    early = [key for key in engine.funnel if int(key[0]) < start]
    assert early and all(engine.funnel[key]["PRE_TRADE"] >= 0 for key in early)


def test_truncating_history_breaks_warmup_regression(tmp_path: Path) -> None:
    """回归对照：把 history_start 也设为 trade_start（按起点截断输入）会让预热断言失败（D-GEN1）。"""
    days = trading_days(count=160)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    start = days_int[120]
    truncated = build_engine(store, days_int, trade_start=start, history_start=start)
    truncated.run()
    assert int(truncated._frames[PRODUCT]["trading_day"].iloc[0]) == start
    # 输入被截断时：预热完成日永不满足、起点当日日线 Regime 无效 → 预热充分性测试会失败。
    assert truncated._warmup_day[PRODUCT] == 99999999
    assert truncated._regime[(PRODUCT, 0.4)].get(start) is None

