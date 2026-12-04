"""引擎日终任务：策略 on_day_end、期限结构 ry 次日生效、日终类输入的时点。设计 §5.1、§7.1。"""

from __future__ import annotations

from pathlib import Path

import pytest

from backtest.costs import CostModel
from backtest.engine import BacktestEngine, run_backtest
from cta.config import load_research
from cta.models import Bar, Signal
from cta.strategies.base import Strategy, StrategyContext
from tests.test_engine import (
    OLD,
    NEW,
    PRODUCT,
    bars_frame,
    contracts_meta,
    make_store,
    rolls_frame,
    trading_days,
)

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")


class Recorder(Strategy):
    """记录日终与盘中上下文时点的测试策略（设计 §5.1、§5.9）。"""

    name = "I"
    PRODUCTS = (PRODUCT,)

    def __init__(self, cfg, scale="normal"):
        super().__init__(cfg, scale)
        self.day_end: list[tuple] = []
        self.bars_seen: list[tuple] = []

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": 5, "1d": 5}

    def on_day_end(self, ctx: StrategyContext, trading_day: int) -> None:
        self.day_end.append(
            (
                int(trading_day),
                ctx.term(PRODUCT),
                ctx.regime(PRODUCT, 0.4),
                int(ctx.next_trading_day()),
            )
        )

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        self.bars_seen.append((int(bar.trading_day), ctx.term(PRODUCT), ctx.regime(PRODUCT, 0.4)))
        return []


def test_products_of_has_no_whitelist() -> None:
    from cta.strategies.a_breakout import BreakoutStrategy

    engine = BacktestEngine.__new__(BacktestEngine)
    engine.cfg = CFG
    engine._scope = {}
    strategy = BreakoutStrategy(CFG, "normal")
    scope = engine._products_of(strategy)
    assert set(scope) == set(CFG.universe.candidate_products())
    assert "FG" in scope and "c" in scope


def test_day_end_term_and_regime_apply_next_day(tmp_path) -> None:
    days = trading_days(count=10)
    frames = {
        OLD: bars_frame(days, OLD, start_price=3000.0),
        NEW: bars_frame(days, NEW, start_price=2900.0),
    }
    store = make_store(tmp_path, frames, rolls_frame(days), contracts_meta())
    strategy = Recorder(CFG, "normal")
    result = run_backtest(
        CFG,
        store,
        [strategy],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=int(days[-1].strftime("%Y%m%d")),
        no_universe=True,
        products=[PRODUCT],
    )
    assert result.trades == []
    assert strategy.day_end, "每个交易日结束都应调用 on_day_end"
    # 第 1 天：没有前一交易日日终结果
    first_day = strategy.day_end[0][0]
    first_bars = [item for item in strategy.bars_seen if item[0] == first_day]
    assert first_bars and all(item[1] is None for item in first_bars)

    # 期限结构：主力 3000 系列高于次主力 2900 系列 → ry 为正
    terms = [item[1] for item in strategy.day_end if item[1] is not None]
    assert terms and all(value > 0.0 for value in terms)

    # 日终结果在下一交易日生效：on_day_end(d) 与 on_bar(next_day) 的 term/regime 一致
    for day, term, regime, next_day in strategy.day_end:
        seen = [item for item in strategy.bars_seen if item[0] == next_day]
        if not seen:
            continue
        assert seen[0][1] == pytest.approx(term) if term is not None else seen[0][1] is None
        assert seen[0][2] == regime


def test_next_trading_day_matches_calendar(tmp_path) -> None:
    days = trading_days(count=6)
    frames = {OLD: bars_frame(days, OLD), NEW: bars_frame(days, NEW, start_price=2950.0)}
    store = make_store(tmp_path, frames, rolls_frame(days), contracts_meta())
    strategy = Recorder(CFG, "normal")
    run_backtest(
        CFG,
        store,
        [strategy],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=int(days[-1].strftime("%Y%m%d")),
        no_universe=True,
        products=[PRODUCT],
    )
    for index, item in enumerate(strategy.day_end[:-1]):
        assert item[3] == strategy.day_end[index + 1][0]
