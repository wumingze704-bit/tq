"""策略 K 单元测试：假突破识别、收回触发、止损、止盈/环境退出、env 两种取值。设计 §5.10。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

from cta.clock import to_ns
from cta.config import load_research
from cta.models import Bar, PositionState
from cta.strategies.k_keltner_fade import KeltnerFadeStrategy

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
START = to_ns(datetime(2026, 1, 5, 9, 0))


def make_frame(closes: list[float], *, half_range: float = 1.0) -> pd.DataFrame:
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
            "atr": [6.0] * n,
        }
    )


def oscillation(n: int) -> list[float]:
    return [1000.0 + (2.0 if index % 3 == 0 else -2.0 if index % 3 == 1 else 0.0) for index in range(n)]


def fake_breakout_frame(n: int = 60, reclaim: bool = True) -> pd.DataFrame:
    closes = oscillation(n)
    closes[-2] = 995.0                 # 假突破根：low 990 刺破通道与前低
    closes[-1] = 1000.0 if reclaim else 991.0
    frame = make_frame(closes)
    frame.loc[frame.index[-2], "low"] = 990.0
    frame.loc[frame.index[-2], "high"] = 996.0
    frame.loc[frame.index[-2], "open"] = 994.5
    frame.loc[frame.index[-1], "low"] = min(closes[-2], closes[-1]) - 1.0
    frame.loc[frame.index[-1], "high"] = max(closes[-2], closes[-1]) + 1.0
    return frame


class FakeContext:
    def __init__(self, frame: pd.DataFrame, *, label: str = "FLAT", adx: float = 10.0) -> None:
        self.frame = frame
        self.label = label
        self.adx = adx
        self.index = len(frame) - 1
        self.pos = None
        self.trading_day = int(frame["trading_day"].iloc[-1])
        self.next_day = 20260106
        self.warmed_flag = True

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
        return self.adx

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
        product="FG", symbol="CZCE.FG509", strategy="K", scale="normal", direction=direction,
        volume=1, entry_price=1000.0, entry_time=0, entry_trading_day=entry_day, entry_atr=10.0,
        initial_stop=980.0, stop=980.0, risk_period="1h", ladder_step=None, ladder_stop=None,
        r_price=20.0, r_money=200.0, mfe_price=1000.0, mae_price=1000.0, bars_held=1,
        phase="INITIAL", phase_before_roll="", signal_id="K:FG:1:1:ENTRY",
    )


def run_all(strategy, ctx, frame, start: int = 40):
    out = []
    for index in range(start, len(frame)):
        ctx.index = index
        out.extend(strategy.on_bar(ctx, bar_of(frame, index)))
    return out


def test_fake_breakout_reclaim_entry_and_stop() -> None:
    frame = fake_breakout_frame()
    strategy = KeltnerFadeStrategy(CFG, "normal")
    ctx = FakeContext(frame)
    signals = run_all(strategy, ctx, frame)
    assert len(signals) == 1
    signal = signals[0]
    assert signal.direction == 1 and signal.risk_period == "1h"
    assert signal.atr == pytest.approx(10.0)
    # stop_raw = ext − 0.25 × ATR_r = 990 − 2.5 = 987.5；向上取整到 1 跳 → 13 点
    assert signal.stop_price == pytest.approx(987.0)
    assert signal.stop_dist == pytest.approx(13.0)
    # score = 0.5 × clip((prior_low − ext) / ATR) = 0.5 × 0.7
    assert signal.score == pytest.approx(0.35)


def test_no_reclaim_within_window_returns_idle() -> None:
    n = 63
    closes = oscillation(n)
    closes[-3] = 995.0
    closes[-2] = 991.0
    closes[-1] = 991.0
    frame = make_frame(closes)
    frame.loc[frame.index[-3], "low"] = 990.0
    frame.loc[frame.index[-3], "high"] = 996.0
    strategy = KeltnerFadeStrategy(CFG, "normal")
    ctx = FakeContext(frame)
    assert run_all(strategy, ctx, frame) == []
    assert strategy._state("FG").machine.state == "IDLE"


def test_flat_env_blocks_trend_regime() -> None:
    frame = fake_breakout_frame()
    strategy = KeltnerFadeStrategy(CFG, "normal")
    ctx = FakeContext(frame, label="UP")
    assert run_all(strategy, ctx, frame) == []
    assert strategy._state("FG").machine.state == "GATED"


def test_adx_gate_blocks_flat_env() -> None:
    frame = fake_breakout_frame()
    strategy = KeltnerFadeStrategy(CFG, "normal")
    ctx = FakeContext(frame, label="FLAT", adx=25.0)     # > adx_max（20）
    assert run_all(strategy, ctx, frame) == []


def test_flat_or_with_trend_allows_aligned_long() -> None:
    frame = fake_breakout_frame()
    strategy = KeltnerFadeStrategy(CFG, "aggressive")   # env = flat_or_with_trend
    ctx = FakeContext(frame, label="UP", adx=30.0)      # ADX 高但顺日线方向
    signals = run_all(strategy, ctx, frame)
    assert len(signals) == 1 and signals[0].direction == 1


def test_take_profit_exit_and_same_day_defer() -> None:
    frame = make_frame([1000.0] * 60)
    strategy = KeltnerFadeStrategy(CFG, "normal")
    ctx = FakeContext(frame, label="FLAT")

    ctx.pos = position(direction=1, entry_day=20260101)
    ctx.index = len(frame) - 1
    signals = strategy.on_bar(ctx, bar_of(frame, len(frame) - 1))
    assert len(signals) == 1 and signals[0].reason == "K_TAKE_PROFIT"

    other = KeltnerFadeStrategy(CFG, "normal")
    ctx.pos = position(direction=1, entry_day=20260105)
    assert other.on_bar(ctx, bar_of(frame, len(frame) - 1)) == []
    assert other._state("FG").pending_exit_day == 20260106


def test_environment_exit_on_adx_overheat() -> None:
    frame = make_frame([1000.0] * 60)
    strategy = KeltnerFadeStrategy(CFG, "normal")
    ctx = FakeContext(frame, label="FLAT", adx=30.0)   # > adx_max + adx_exit_add（25）
    ctx.pos = position(direction=1, entry_day=20260101)
    ctx.index = len(frame) - 1
    signals = strategy.on_bar(ctx, bar_of(frame, len(frame) - 1))
    assert len(signals) == 1 and signals[0].reason == "K_ENV_EXIT"


def test_shift_invariance_of_entry() -> None:
    frame = fake_breakout_frame()
    shifted = frame.assign(
        open=frame["open"] + 200.0,
        high=frame["high"] + 200.0,
        low=frame["low"] + 200.0,
        close=frame["close"] + 200.0,
    )
    base = run_all(KeltnerFadeStrategy(CFG, "normal"), FakeContext(frame), frame)
    moved = run_all(KeltnerFadeStrategy(CFG, "normal"), FakeContext(shifted), shifted)
    assert len(base) == len(moved) == 1
    assert moved[0].bar_datetime == base[0].bar_datetime
    assert moved[0].stop_price == pytest.approx(base[0].stop_price + 200.0)
    assert moved[0].score == pytest.approx(base[0].score)


def test_truncation_invariance_of_entry() -> None:
    frame = fake_breakout_frame()
    full = run_all(KeltnerFadeStrategy(CFG, "normal"), FakeContext(frame), frame)
    part = frame.iloc[:-1].copy()
    part.loc[part.index[-1], "close"] = 995.0          # 只保留假突破根（尚无收回）
    cut = run_all(KeltnerFadeStrategy(CFG, "normal"), FakeContext(part), part)
    assert cut == []
    assert [(s.bar_datetime, s.direction) for s in full][-1][0] == int(frame["datetime"].iloc[-1])


def test_scale_switch_keeps_armed_state() -> None:
    strategy = KeltnerFadeStrategy(CFG, "normal")
    state = strategy._state("FG")
    state.machine.state = "ARMED"
    state.side = 1
    state.prior = 997.0
    strategy.set_scale("conservative")
    assert state.machine.state == "ARMED" and state.prior == 997.0
    assert strategy.params["k"] == 2.0

