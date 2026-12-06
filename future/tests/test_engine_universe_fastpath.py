"""D-64 等价性：交易池日终规则的缓存化实现与直接 pandas 口径逐项相同（真实数据、离线）。

旧实现（HEAD 中 `backtest/engine.py` 的 `locked_recent` / `_atr_at` / `_main_at`）在测试内以
参考实现保留；本文件要求两套口径对同一批 (品种, 交易日) 给出完全相同的结果。
"""

from __future__ import annotations

import math
from bisect import bisect_right
from pathlib import Path

import pytest

from backtest.costs import CostModel
from backtest.engine import BacktestEngine
from backtest.run import build_strategies
from cta.broker.sim import limit_prices
from cta.config import load_research
from cta.data.store import KlineStore
from cta.universe import is_limit_locked

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
PRODUCTS = ("rb", "c")
DAYS = (20190110, 20190215, 20190320, 20190415, 20190520, 20190614)


@pytest.fixture(scope="module")
def engine() -> BacktestEngine:
    store = KlineStore(ROOT / "data")
    cost = CostModel(CFG.costs, "base", store.load_contracts())
    return BacktestEngine(
        CFG,
        store,
        build_strategies(CFG, ["A"], "normal"),
        cost=cost,
        data_end=20190630,
        history_start=20190101,
        trade_start=20190301,
        products=list(PRODUCTS),
    )


def reference_locked(market, product: str, day: int, lookback: int, tol_ticks: float) -> bool:
    """旧实现（逐日整表筛选）口径。"""
    pct = market.limit_pct(product)
    result = False
    if pct is None or not math.isfinite(pct):
        return False
    daily = market.daily(product)
    frame = market.splice(product)
    if daily.empty or frame.empty:
        return False
    days = [int(value) for value in daily["trading_day"]]
    index = bisect_right(days, int(day)) - 1
    begin = max(0, index - int(lookback) + 1)
    stamps = frame["trading_day"].astype("int64").to_numpy()
    high = frame["high"].astype(float).to_numpy()
    low = frame["low"].astype(float).to_numpy()
    contracts = frame["contract"].astype(str).to_numpy()
    for position in range(begin, index + 1):
        if position <= 0:
            continue
        prev_close = float(daily["close"].iloc[position - 1])
        up, down = limit_prices(prev_close, pct)
        if up is None and down is None:
            continue
        mask = stamps == int(days[position])
        ticks: dict[str, float] = {}
        for row_high, row_low, contract in zip(high[mask], low[mask], contracts[mask]):
            if row_high != row_low:
                continue
            tick = ticks.get(contract)
            if tick is None:
                tick = float(market.spec(contract).price_tick)
                ticks[contract] = tick
            if is_limit_locked(row_high, row_low, tick, up, down, tol_ticks=float(tol_ticks)):
                result = True
                break
        if result:
            break
    return result


def test_locked_recent_matches_reference(engine: BacktestEngine) -> None:
    market = engine.market
    rules = CFG.universe.rules
    for product in PRODUCTS:
        for day in DAYS:
            got = market.locked_recent(
                product, day, int(rules.limit_lock_lookback_days), float(rules.limit_lock_tol_ticks)
            )
            want = reference_locked(
                market, product, day, int(rules.limit_lock_lookback_days), float(rules.limit_lock_tol_ticks)
            )
            assert got == want, (product, day, got, want)


def test_atr_at_matches_reference(engine: BacktestEngine) -> None:
    for product in PRODUCTS:
        frame = engine._frames[product]
        for day in DAYS:
            usable = frame[frame["trading_day"] <= int(day)]
            want = math.nan if usable.empty else float(usable["atr"].iloc[-1])
            got = engine._atr_at(product, int(day))
            if math.isnan(want):
                assert math.isnan(got)
            else:
                assert got == pytest.approx(want, rel=0, abs=0)


def test_main_at_matches_reference(engine: BacktestEngine) -> None:
    for product in PRODUCTS:
        rolls = engine.market.roll.rolls(product, engine.data_end)
        for day in DAYS:
            usable = rolls[rolls["trading_day"] <= int(day)]
            source = usable if not usable.empty else rolls.iloc[[0]]
            want = "" if rolls.empty else str(source["contract"].iloc[-1])
            assert engine._main_at(product, int(day)) == want, (product, day)
