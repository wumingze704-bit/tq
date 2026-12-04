"""策略 G 单元测试：交叉事件、动量确认、止损与阶梯步长、退出、H4 结算边界。设计 §5.8。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

from cta.clock import to_ns
from cta.config import load_research
from cta.models import Bar, PositionState
from cta.strategies.g_ma_ladder import MaLadderStrategy

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
START = to_ns(datetime(2026, 1, 5, 9, 0))


def make_frame(
    closes: list[float],
    *,
    atr: list[float] | None = None,
    half_range: float = 0.5,
    contract: str = "CZCE.FG509",
) -> pd.DataFrame:
    n = len(closes)
    atr = [6.0] * n if atr is None else atr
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
            "contract": [contract] * n,
            "atr": atr,
        }
    )


class FakeContext:
    def __init__(self, frame: pd.DataFrame, *, label: str = "UP", h4: pd.DataFrame | None = None) -> None:
        self.frame = frame
        self.h4 = h4
        self.index = 0
        self.label = label
        self.pos = None
        self.trading_day = int(frame["trading_day"].iloc[-1])
        self.next_day = 20260106
        self.warmed_flag = True

    def bars(self, product: str, period: str, n: int) -> pd.DataFrame:
        del product
        if period == "1d":
            return pd.DataFrame()
        if period == "h4":
            return pd.DataFrame() if self.h4 is None else self.h4
        return self.frame.iloc[max(0, self.index + 1 - int(n)) : self.index + 1]

    def atr(self, product: str, period: str, n: int = 20) -> float:
        del product, n
        frame = self.frame if period == "1h" else self.h4
        if frame is None or frame.empty:
            return 0.0
        return float(frame["atr"].iloc[-1])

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
        return None

    def active_products(self) -> list[str]:
        return ["FG"]

    def warmed(self, product: str) -> bool:
        del product
        return self.warmed_flag

    def next_trading_day(self) -> int:
        return self.next_day


def bar_of(frame: pd.DataFrame, index: int, product: str = "FG") -> Bar:
    row = frame.iloc[index]
    return Bar(
        product=product,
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


def trend_frame(*, rise: float = 20.0, flat_bars: int = 80, up_bars: int = 60, atr_value: float = 6.0) -> pd.DataFrame:
    closes = [1000.0] * flat_bars + [1000.0 + rise * (index + 1) for index in range(up_bars)]
    return make_frame(closes, atr=[atr_value] * len(closes))


def run_from(strategy: MaLadderStrategy, ctx: FakeContext, frame: pd.DataFrame, start: int):
    out = []
    for index in range(start, len(frame)):
        ctx.index = index
        out.extend(strategy.on_bar(ctx, bar_of(frame, index)))
    return out


def test_entry_after_cross_and_momentum() -> None:
    frame = trend_frame()
    strategy = MaLadderStrategy(CFG, "normal")
    ctx = FakeContext(frame)
    signals = run_from(strategy, ctx, frame, 70)
    assert signals, "交叉 + 动量确认后应产生 ENTRY"
    signal = signals[0]
    state = strategy._state("FG")
    assert signal.strategy == "G" and signal.period == "1h"
    assert signal.risk_period == "h4" and signal.atr == pytest.approx(10.0)
    assert signal.ladder_step == pytest.approx(1.2 * 10.0)      # step × ATR_r
    trigger_index = int(frame.index[frame["datetime"] == signal.bar_datetime][0])
    cross_index = int(frame.index[frame["datetime"] == state.cross_dt][0])
    stop_raw = float(frame["low"].iloc[cross_index : trigger_index + 1].min()) - 0.25 * 10.0
    distance = min(20.0, max(10.0, abs(signal.ref_price - stop_raw)))
    assert signal.stop_dist == pytest.approx(distance)
    assert signal.stop_price == pytest.approx(signal.ref_price - distance)


def test_regime_filter_blocks_counter_trend_long() -> None:
    frame = trend_frame()
    strategy = MaLadderStrategy(CFG, "normal")
    ctx = FakeContext(frame, label="DOWN")
    assert run_from(strategy, ctx, frame, 70) == []
    assert strategy._state("FG").machine.state in {"IDLE", "GATED"}


def test_cross_window_expiry_without_momentum() -> None:
    frame = trend_frame(rise=1.0, up_bars=120, atr_value=100.0)   # 动量远低于 m（0.8 × 100）
    strategy = MaLadderStrategy(CFG, "normal")
    ctx = FakeContext(frame)
    assert run_from(strategy, ctx, frame, 70) == []
    # 交叉超出 cross_window 后回到 IDLE（不会被同一交叉反复武装）
    assert strategy._state("FG").machine.state == "IDLE"


def test_exit_on_ema_cross_down() -> None:
    closes = [1000.0] * 100 + [1000.0 + 20.0 * index for index in range(30)]
    closes += [closes[-1] - 30.0 * index for index in range(1, 40)]
    frame = make_frame(closes)
    strategy = MaLadderStrategy(CFG, "normal")
    ctx = FakeContext(frame)
    ctx.index = len(frame) - 1
    ctx.pos = PositionState(
        product="FG", symbol="CZCE.FG509", strategy="G", scale="normal", direction=1, volume=1,
        entry_price=1500.0, entry_time=0, entry_trading_day=20260101, entry_atr=10.0,
        initial_stop=1480.0, stop=1480.0, risk_period="h4", ladder_step=12.0, ladder_stop=None,
        r_price=20.0, r_money=200.0, mfe_price=1500.0, mae_price=1500.0, bars_held=5,
        phase="TRAILING", phase_before_roll="", signal_id="G:FG:1:1:ENTRY",
    )
    signals = strategy.on_bar(ctx, bar_of(frame, len(frame) - 1))
    assert len(signals) == 1 and signals[0].kind == "EXIT" and signals[0].reason == "G_CROSS_EXIT"


def test_same_day_entry_defers_strategy_exit() -> None:
    closes = [1000.0] * 100 + [1000.0 + 20.0 * index for index in range(30)]
    closes += [closes[-1] - 30.0 * index for index in range(1, 40)]
    frame = make_frame(closes)
    strategy = MaLadderStrategy(CFG, "normal")
    ctx = FakeContext(frame)
    ctx.index = len(frame) - 1
    ctx.pos = PositionState(
        product="FG", symbol="CZCE.FG509", strategy="G", scale="normal", direction=1, volume=1,
        entry_price=1500.0, entry_time=0, entry_trading_day=20260105, entry_atr=10.0,
        initial_stop=1480.0, stop=1480.0, risk_period="h4", ladder_step=12.0, ladder_stop=None,
        r_price=20.0, r_money=200.0, mfe_price=1500.0, mae_price=1500.0, bars_held=1,
        phase="INITIAL", phase_before_roll="", signal_id="G:FG:1:1:ENTRY",
    )
    assert strategy.on_bar(ctx, bar_of(frame, len(frame) - 1)) == []
    assert strategy._state("FG").pending_exit_day == 20260106


def test_h4_scale_only_signals_on_group_close() -> None:
    moments = []
    for index in range(120):
        moments.append(datetime(2026, 1, 5, 9, 0) + pd.Timedelta(hours=4 * index))
    closes = [1000.0] * 80 + [1000.0 + 25.0 * index for index in range(40)]
    h4 = pd.DataFrame(
        {
            "datetime": [to_ns(value) for value in moments],
            "available_from": [to_ns(value + pd.Timedelta(hours=3)) for value in moments],
            "trading_day": [int(value.strftime("%Y%m%d")) for value in moments],
            "open": [value - 0.5 for value in closes],
            "high": [value + 1.0 for value in closes],
            "low": [value - 1.0 for value in closes],
            "close": closes,
            "volume": [100.0] * len(closes),
            "open_oi": [1000.0] * len(closes),
            "close_oi": [1000.0] * len(closes),
            "contract": ["CZCE.FG509"] * len(closes),
            "atr": [8.0] * len(closes),
        }
    )
    strategy = MaLadderStrategy(CFG, "conservative")
    ctx = FakeContext(make_frame([1000.0] * 10), h4=h4)
    middle = int(h4["available_from"].iloc[-2])
    bar = bar_of(make_frame([1000.0] * 10), 0)
    assert strategy.on_bar(ctx, Bar(**{**bar.__dict__, "datetime": middle})) == []



def _h4_frame() -> pd.DataFrame:
    moments = [datetime(2026, 1, 5, 9, 0) + pd.Timedelta(hours=4 * index) for index in range(120)]
    closes = [1000.0] * 80 + [1000.0 + 25.0 * index for index in range(40)]
    return pd.DataFrame(
        {
            "datetime": [to_ns(value) for value in moments],
            "available_from": [to_ns(value + pd.Timedelta(hours=3)) for value in moments],
            "trading_day": [int(value.strftime("%Y%m%d")) for value in moments],
            "open": [value - 0.5 for value in closes],
            "high": [value + 1.0 for value in closes],
            "low": [value - 1.0 for value in closes],
            "close": closes,
            "volume": [100.0] * len(closes),
            "open_oi": [1000.0] * len(closes),
            "close_oi": [1000.0] * len(closes),
            "contract": ["CZCE.FG509"] * len(closes),
            "atr": [8.0] * len(closes),
        }
    )


def test_h4_scale_entry_on_group_close() -> None:
    h4 = _h4_frame()
    strategy = MaLadderStrategy(CFG, "conservative")
    base = make_frame([1000.0] * 2)
    ctx = FakeContext(base)
    signals = []
    for index in range(60, len(h4)):
        ctx.h4 = h4.iloc[: index + 1]
        row = h4.iloc[index]
        bar = Bar(
            product="FG",
            period="1h",
            datetime=int(row["available_from"]),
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
        signals.extend(strategy.on_bar(ctx, bar))
    assert signals and signals[0].period == "h4" and signals[0].direction == 1


def _run(frame: pd.DataFrame) -> list:
    strategy = MaLadderStrategy(CFG, "normal")
    ctx = FakeContext(frame)
    return run_from(strategy, ctx, frame, 70)


def test_truncation_invariance() -> None:
    frame = trend_frame()
    full = _run(frame)
    part = frame.iloc[:150]
    cut = _run(part)
    want = [signal for signal in full if signal.bar_datetime <= int(part["datetime"].iloc[-1])]
    assert [(s.bar_datetime, s.direction, float(s.stop_price)) for s in cut] == [
        (s.bar_datetime, s.direction, float(s.stop_price)) for s in want
    ]


def test_shift_invariance() -> None:
    frame = trend_frame()
    shifted = frame.assign(
        open=frame["open"] + 50.0,
        high=frame["high"] + 50.0,
        low=frame["low"] + 50.0,
        close=frame["close"] + 50.0,
    )
    base = _run(frame)[0]
    moved = _run(shifted)[0]
    assert moved.direction == base.direction and moved.bar_datetime == base.bar_datetime
    assert moved.stop_price == pytest.approx(base.stop_price + 50.0)
    assert moved.ladder_step == pytest.approx(base.ladder_step)


def test_scale_switch_keeps_cross_state() -> None:
    strategy = MaLadderStrategy(CFG, "normal")
    state = strategy._state("FG")
    state.machine.state = "ARMED"
    state.cross_dt = 12345
    state.extreme = 990.0
    strategy.set_scale("conservative")
    assert state.machine.state == "ARMED" and state.cross_dt == 12345
    assert strategy.params["period"] == "h4"

