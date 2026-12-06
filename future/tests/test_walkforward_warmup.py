"""D-63：样本内运行限定预热窗口（设计 §7.1 预热与样本边界、§7.4 第 2 条）。

验证：`warmup_start` 只回退所需交易日数，且该窗口足以让引擎在设计口径下完成预热。
"""

from __future__ import annotations

from pathlib import Path

from backtest.costs import CostModel
from backtest.engine import BacktestEngine
from backtest.run import build_strategies
from backtest.walkforward import IS_WARMUP_TRADING_DAYS, warmup_start
from cta.clock import TradingCalendar
from cta.config import load_research
from cta.data.store import KlineStore

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")


def test_warmup_start_walks_back_required_days() -> None:
    calendar = TradingCalendar.load(ROOT / "data" / "calendar.csv")
    day = 20190701
    got = warmup_start(day, calendar, IS_WARMUP_TRADING_DAYS)
    expected = day
    for _ in range(IS_WARMUP_TRADING_DAYS):
        expected = int(calendar.prev_trading_day(expected))
    assert got == expected
    assert got < day


def test_warmup_start_clamps_to_first_trading_day() -> None:
    calendar = TradingCalendar.load(ROOT / "data" / "calendar.csv")
    first = int(calendar.days[0])
    assert warmup_start(first + 1, calendar, IS_WARMUP_TRADING_DAYS) == first


def test_warmup_window_satisfies_design_warmup() -> None:
    """设计 §7.1：预热完成后才允许开仓；有限窗口必须让 `_warmup_day ≤ trade_start`。"""
    calendar = TradingCalendar.load(ROOT / "data" / "calendar.csv")
    trade_start = 20190701
    data_end = 20190930
    history_start = warmup_start(trade_start, calendar, IS_WARMUP_TRADING_DAYS)
    store = KlineStore(ROOT / "data")
    cost = CostModel(CFG.costs, "base", store.load_contracts())
    engine = BacktestEngine(
        CFG,
        store,
        build_strategies(CFG, ["A"], "normal"),
        cost=cost,
        data_end=data_end,
        history_start=history_start,
        trade_start=trade_start,
        products=["rb", "c"],
        calendar=calendar,
    )
    engine.run()
    for product in ("rb", "c"):
        assert engine._warmup_day[product] <= trade_start, (product, engine._warmup_day[product])
