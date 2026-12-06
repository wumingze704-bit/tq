"""D-63：样本内运行限定预热窗口（设计 §7.1 预热与样本边界、§7.4 第 2 条）。

验证：`warmup_start` 只回退所需交易日数，且该窗口足以让引擎在设计口径下完成预热。
"""

from __future__ import annotations

import math
from pathlib import Path

from backtest.costs import CostModel
from backtest.engine import BacktestEngine
from backtest.run import build_strategies
from backtest.walkforward import IS_WARMUP_TRADING_DAYS, warmup_start
from cta.clock import TradingCalendar
from cta.config import STRATEGY_NAMES, load_research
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
    """设计 §7.1：预热完成后才允许开仓；有限窗口必须让 `_warmup_day ≤ trade_start`。

    `_warmup_day` 由构造函数内的 `BacktestEngine._prepare` 用真实 1H 数据计算，
    与事件推进无关；此处不再跑整段 `run()`（旧版完整重放 130 个预热交易日 + 3 个月样本，
    单测耗时 > 120 s 会触发 pytest-timeout，见 D-66）。
    """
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
    for product in ("rb", "c"):
        assert engine._warmup_day[product] <= trade_start, (product, engine._warmup_day[product])


def test_is_warmup_window_covers_all_strategy_requirements() -> None:
    """设计 §7.1：样本内预热窗口 ≥ 全部启用策略与池统计的最大预热需求 + 10 个交易日缓冲。

    该断言把 `IS_WARMUP_TRADING_DAYS` 与 `warmup_bars()` 绑定：任何策略未来的预热需求
    超过窗口时测试失败，必须同步调整窗口，不能静默让样本内指标从半预热状态开始。
    """
    need_days = 0
    need_1h = 0
    for name in STRATEGY_NAMES:
        for scale in ("conservative", "normal", "aggressive"):
            strategy = build_strategies(CFG, [name], scale)[0]
            need = strategy.warmup_bars()
            need_days = max(
                need_days,
                int(need.get("1d", 0) or 0),
                int(math.ceil(int(need.get("h4", 0) or 0) / 3.0)),
            )
            need_1h = max(need_1h, int(need.get("1h", 0) or 0))
    assert IS_WARMUP_TRADING_DAYS >= need_days + 10, (IS_WARMUP_TRADING_DAYS, need_days)
    # 单个交易日最少有 3 根 1H（无夜盘品种的日盘时段），窗口必须覆盖 1H 根数需求。
    assert IS_WARMUP_TRADING_DAYS * 3 >= need_1h, (IS_WARMUP_TRADING_DAYS, need_1h)
