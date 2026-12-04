"""策略 I 单元测试：ry 连击、候选有效期、1H 择时、ry/Regime 退出。设计 §5.9。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

from cta.clock import to_ns
from cta.config import load_research
from cta.models import Bar, PositionState
from cta.strategies.i_carry import CarryStrategy

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
START = to_ns(datetime(2026, 1, 5, 9, 0))


def make_frame(closes: list[float], *, atr: float = 10.0, half_range: float = 1.0) -> pd.DataFrame:
    n = len(closes)
    return pd.DataFrame(
        {
            "datetime": [START + i * 3_600_000_000_000 for i in range(n)],
            "trading_day": [20260105] * n,
            "open": [value - half_range / 2 for value in closes],
            "high": [value + half_range for value in closes],
            "low": [value - half_range for value in closes],
            "close": list(closes),
            "volume": [100.0] * n,
            "open_oi": [1000.0] * n,
            "close_oi": [1000.0] * n,
            "contract": ["CZCE.FG509"] * n,
            "atr": [atr] * n,
        }
    )


class FakeContext:
    def __init__(self, frame: pd.DataFrame, *, ry: float | None = 0.12, label: str = "UP") -> None:
        self.frame = frame
        self.ry = ry
        self.label = label
        self.index = len(frame) - 1
        self.pos = None
        self.next_day = 20260106
        self.warmed_flag = True
        self.trading_day = int(frame["trading_day"].iloc[-1])

    def bars(self, product: str, period: str, n: int) -> pd.DataFrame:
        del product, period
        return self.frame.iloc[max(0, self.index + 1 - int(n)) : self.index + 1]

    def atr(self, product: str, period: str, n: int = 20) -> float:
        del product, period, n
        return 10.0

    def risk_atr(self, product: str, period: str) -> float:
        del product, period
        return 10.0

    def regime(self, product: str, theta: float) -> str:
        del product, theta
        return self.label

    def adx_d(self, product: str) -> float:
        del product
        return 20.0

    def vol_ratio(self, product: str) -> float:
        del product
        return 1.0

    def contract_series(self, contract: str, period: str, n: int) -> pd.DataFrame:
        del contract, period, n
        return pd.DataFrame()

    def price_tick(self, product: str) -> float:
        del product
        return 1.0

    def position(self, strategy: str, product: str):
        del strategy, product
        return self.pos

    def term(self, product: str) -> float | None:
        del product
        return self.ry

    def active_products(self) -> list[str]:
        return ["FG"]

    def warmed(self, product: str) -> bool:
        del product
        return self.warmed_flag

    def next_trading_day(self) -> int:
        return self.next_day


def bar_of(frame: pd.DataFrame, index: int) -> Bar:
    row = frame.iloc[index]
    return Bar(
        product="FG",
        period="1h",
        datetime=int(row["datetime"]),
        trading_day=int(row["trading_day"]),
        open=float(row["open"]),
        high=float(row["high"]),
        low=float(row["low"]),
        close=float(row["close"]),
        volume=int(row["volume"]),
        open_oi=int(row["open_oi"]),
        close_oi=int(row["close_oi"]),
        contract=str(row["contract"]),
    )


def position(direction: int = 1, entry_day: int = 20260101) -> PositionState:
    return PositionState(
        product="FG", symbol="CZCE.FG509", strategy="I", scale="normal", direction=direction,
        volume=1, entry_price=1000.0, entry_time=0, entry_trading_day=entry_day, entry_atr=10.0,
        initial_stop=980.0, stop=980.0, risk_period="h4", ladder_step=None, ladder_stop=None,
        r_price=20.0, r_money=200.0, mfe_price=1000.0, mae_price=1000.0, bars_held=1,
        phase="INITIAL", phase_before_roll="", signal_id="I:FG:1:1:ENTRY",
    )


def test_confirm_two_days_builds_long_candidate() -> None:
    frame = make_frame([1000.0] * 40)
    ctx = FakeContext(frame, ry=0.12)
    strategy = CarryStrategy(CFG, "normal")
    strategy.on_day_end(ctx, 20260105)
    assert strategy._state("FG").candidate == 0          # 1 日不确认
    ctx.next_day = 20260107
    strategy.on_day_end(ctx, 20260106)
    state = strategy._state("FG")
    assert state.candidate == 1 and state.days_left == 5   # entry_window（normal）


def test_candidate_expires_after_entry_window() -> None:
    frame = make_frame([1000.0] * 40)
    ctx = FakeContext(frame, ry=0.12)
    strategy = CarryStrategy(CFG, "normal")
    strategy.on_day_end(ctx, 20260105)
    strategy.on_day_end(ctx, 20260106)
    assert strategy._state("FG").candidate == 1
    ctx.ry = 0.0
    for day in range(20260107, 20260113):
        ctx.next_day = day + 1
        strategy.on_day_end(ctx, day)
    assert strategy._state("FG").candidate == 0


def test_long_entry_on_pullback_and_reclaim() -> None:
    closes = [1000.0] * 39 + [1002.0]
    frame = make_frame(closes)
    ctx = FakeContext(frame, ry=0.12)
    strategy = CarryStrategy(CFG, "normal")
    strategy.on_day_end(ctx, 20260105)
    ctx.next_day = 20260107
    strategy.on_day_end(ctx, 20260106)
    ctx.index = len(frame) - 1
    signals = strategy.on_bar(ctx, bar_of(frame, len(frame) - 1))
    assert len(signals) == 1
    signal = signals[0]
    assert signal.direction == 1 and signal.risk_period == "h4"
    assert signal.atr == pytest.approx(10.0)
    assert signal.stop_dist == pytest.approx(20.0)
    assert signal.score == pytest.approx(0.6)             # 0.12 / (2 × 0.10)
    assert strategy._state("FG").candidate == 0


def test_no_touch_blocks_entry() -> None:
    closes = [1000.0] * 39 + [1060.0]
    frame = make_frame(closes)
    ctx = FakeContext(frame, ry=0.12)
    strategy = CarryStrategy(CFG, "normal")
    strategy.on_day_end(ctx, 20260105)
    strategy.on_day_end(ctx, 20260106)
    ctx.index = len(frame) - 1
    assert strategy.on_bar(ctx, bar_of(frame, len(frame) - 1)) == []   # low 从未回踩 EMA20


def test_short_entry_symmetric() -> None:
    closes = [1000.0] * 39 + [998.0]
    frame = make_frame(closes)
    frame.loc[frame.index[-1], "open"] = 1000.0
    frame.loc[frame.index[-1], "high"] = 1000.0
    frame.loc[frame.index[-1], "low"] = 997.0
    ctx = FakeContext(frame, ry=-0.12, label="DOWN")
    strategy = CarryStrategy(CFG, "normal")
    strategy.on_day_end(ctx, 20260105)
    ctx.next_day = 20260107
    strategy.on_day_end(ctx, 20260106)
    ctx.index = len(frame) - 1
    signals = strategy.on_bar(ctx, bar_of(frame, len(frame) - 1))
    assert len(signals) == 1 and signals[0].direction == -1


def test_ry_exit_scheduled_for_next_day() -> None:
    frame = make_frame([1000.0] * 40)
    ctx = FakeContext(frame, ry=0.01)                     # < 0.10 × 0.5
    strategy = CarryStrategy(CFG, "normal")
    ctx.pos = position(direction=1)
    strategy.on_day_end(ctx, 20260105)
    assert strategy._state("FG").pending_exit_day == 20260106
    frame = frame.assign(trading_day=[20260106] * len(frame))
    ctx.frame = frame
    ctx.index = len(frame) - 1
    signals = strategy.on_bar(ctx, bar_of(frame, len(frame) - 1))
    assert len(signals) == 1 and signals[0].kind == "EXIT" and signals[0].direction == 1


def test_regime_opposite_exit() -> None:
    frame = make_frame([1000.0] * 40)
    ctx = FakeContext(frame, ry=0.20, label="DOWN")       # 持多、日线转为 DOWN
    strategy = CarryStrategy(CFG, "normal")
    ctx.pos = position(direction=1)
    strategy.on_day_end(ctx, 20260105)
    assert strategy._state("FG").pending_exit_day == 20260106


def test_truncation_and_shift_invariance() -> None:
    closes = [1000.0] * 59 + [1002.0]
    frame = make_frame(closes)

    def run(data: pd.DataFrame) -> list:
        ctx = FakeContext(data, ry=0.12)
        strategy = CarryStrategy(CFG, "normal")
        strategy.on_day_end(ctx, 20260105)
        strategy.on_day_end(ctx, 20260106)
        out = []
        for index in range(25, len(data)):
            ctx.index = index
            out.extend(strategy.on_bar(ctx, bar_of(data, index)))
        return out

    full = run(frame)
    part = frame.iloc[:55]
    cut = run(part)
    want = [signal for signal in full if signal.bar_datetime <= int(part["datetime"].iloc[-1])]
    assert [(s.bar_datetime, s.direction) for s in cut] == [
        (s.bar_datetime, s.direction) for s in want
    ]
    shifted = frame.assign(
        open=frame["open"] + 30.0,
        high=frame["high"] + 30.0,
        low=frame["low"] + 30.0,
        close=frame["close"] + 30.0,
    )
    moved = run(shifted)
    assert len(moved) == len(full)
    for left, right in zip(moved, full):
        assert left.direction == right.direction
        assert left.stop_price == pytest.approx(right.stop_price + 30.0)
        assert left.score == pytest.approx(right.score)


def test_scale_switch_keeps_candidate() -> None:
    strategy = CarryStrategy(CFG, "normal")
    state = strategy._state("FG")
    state.candidate = 1
    state.days_left = 4
    strategy.set_scale("conservative")
    assert state.candidate == 1 and state.days_left == 4
    assert strategy.params["entry_window"] == 3

