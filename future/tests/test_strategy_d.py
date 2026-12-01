"""策略 D 单元测试：FLAT/ADX 闸门、超卖确认窗口、止盈与平今规避、无未来函数。设计 §5.6。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from cta.clock import to_ns
from cta.config import load_research
from cta.indicators import bollinger
from cta.models import Bar
from cta.strategies.d_meanrev import MeanRevStrategy

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
START = to_ns(datetime(2026, 1, 5, 9, 0))
ATR = 5.0


class FakeContext:
    def __init__(self, frame: pd.DataFrame, *, label: str = "FLAT", adx: float = 15.0) -> None:
        self.frame = frame
        self.label = label
        self.adx = adx
        self.index = 0
        self.pos = None
        self.trading_day = int(frame["trading_day"].iloc[-1])

    def bars(self, product: str, period: str, n: int) -> pd.DataFrame:
        del product, period
        return self.frame.iloc[max(0, self.index + 1 - int(n)) : self.index + 1]

    def atr(self, product: str, period: str, n: int = 20) -> float:
        del product, period, n
        return ATR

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
        return 0.5

    def position(self, strategy: str, product: str):
        del strategy, product
        return self.pos

    def term(self, product: str) -> float | None:
        del product
        return None


def make_frame(closes: list[float], trading_days: list[int] | None = None) -> pd.DataFrame:
    n = len(closes)
    days = [20260105] * n if trading_days is None else trading_days
    return pd.DataFrame(
        {
            "datetime": [START + i * 3_600_000_000_000 for i in range(n)],
            "trading_day": days,
            "open": [c + 0.2 for c in closes],
            "high": [c + 0.5 for c in closes],
            "low": [c - 0.5 for c in closes],
            "close": list(closes),
            "volume": [100] * n,
            "open_oi": [1000] * n,
            "close_oi": [1000] * n,
            "contract": ["DCE.c2601"] * n,
            "atr": [ATR] * n,
            "vol_ratio": [1.0] * n,
        }
    )


def bar_of(frame: pd.DataFrame, index: int, product: str = "c") -> Bar:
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


def run_all(strategy: MeanRevStrategy, ctx: FakeContext, frame: pd.DataFrame):
    out = []
    for index in range(len(frame)):
        ctx.index = index
        out.extend(strategy.on_bar(ctx, bar_of(frame, index)))
    return out


def meanrev_frame(*, back_inside: bool = True) -> pd.DataFrame:
    """震荡 → 连续下跌（超卖）→ 回到带内（确认）的 1H 序列。"""
    closes: list[float] = []
    for i in range(40):
        closes.append(1000.0 + (4.0 if i % 2 == 0 else -4.0))
    for _ in range(20):
        closes.append(closes[-1] - 2.0)
    closes.append(0.0)
    frame = make_frame(closes)
    last = len(frame) - 1
    if back_inside:
        frame.loc[last, "close"] = 1000.0
    else:
        frame.loc[last, "close"] = float(frame.loc[last - 1, "close"]) - 1.0
    frame.loc[last, "high"] = frame.loc[last, "close"] + 0.5
    frame.loc[last, "low"] = frame.loc[last, "close"] - 0.5
    frame.loc[last, "open"] = frame.loc[last, "close"] - 0.2
    armed = last - 1
    # 把超卖根压到布林下轨之外（带宽随样本变化，逐次下移直到满足条件）
    for _ in range(60):
        _, _, lower = bollinger(frame["close"].astype(float), 20, 2.2)
        if float(np.asarray(frame["close"], float)[armed]) < float(np.asarray(lower, float)[armed]):
            break
        frame.loc[armed, "close"] = float(frame.loc[armed, "close"]) - 1.0
        frame.loc[armed, "low"] = float(frame.loc[armed, "close"]) - 0.5
        frame.loc[armed, "high"] = float(frame.loc[armed, "close"]) + 0.5
    return frame


def test_oversold_entry_and_stop() -> None:
    frame = meanrev_frame()
    upper, mid, lower = bollinger(frame["close"].astype(float), 20, 2.2)
    armed = len(frame) - 2
    assert float(np.asarray(frame["close"], float)[armed]) < float(np.asarray(lower, float)[armed])
    ctx = FakeContext(frame)
    signals = run_all(MeanRevStrategy(CFG, "normal"), ctx, frame)
    assert len(signals) == 1
    signal = signals[0]
    assert signal.direction == 1
    assert signal.stop_dist == pytest.approx(2.0 * ATR)     # 原始距离过远 → 夹逼到 2×ATR
    assert signal.stop_price == pytest.approx(signal.ref_price - signal.stop_dist)
    assert 0.0 <= signal.score <= 1.0


def test_gate_requires_flat_regime() -> None:
    frame = meanrev_frame()
    ctx = FakeContext(frame, label="UP")
    assert run_all(MeanRevStrategy(CFG, "normal"), ctx, frame) == []


def test_gate_requires_low_adx() -> None:
    frame = meanrev_frame()
    ctx = FakeContext(frame, adx=30.0)      # adx_max = 20
    assert run_all(MeanRevStrategy(CFG, "normal"), ctx, frame) == []


def test_trigger_window_expires() -> None:
    frame = meanrev_frame()
    ctx = FakeContext(frame)
    strategy = MeanRevStrategy(CFG, "normal")
    index = len(frame) - 1
    ctx.index = index
    state = strategy._state("c")
    state.machine.on_context(True)
    state.machine.arm()
    state.side = 1
    state.armed_index = index - 5              # 超过 trigger_bars = 3
    state.extreme = float(frame["low"].iloc[index])
    assert strategy.on_bar(ctx, bar_of(frame, index)) == []
    assert state.machine.state == "IDLE"


def test_take_profit_and_same_day_deferral() -> None:
    frame = meanrev_frame()
    strategy = MeanRevStrategy(CFG, "normal")
    ctx = FakeContext(frame)
    index = len(frame) - 1
    ctx.index = index
    ctx.pos = SimpleNamespace(
        product="c", direction=1, entry_price=990.0, r_price=10.0,
        entry_trading_day=20260104, phase="INITIAL",
    )
    signals = strategy.on_bar(ctx, bar_of(frame, index))
    assert len(signals) == 1 and signals[0].kind == "EXIT"

    ctx.pos = SimpleNamespace(
        product="c", direction=1, entry_price=990.0, r_price=10.0,
        entry_trading_day=20260105, phase="INITIAL",     # 同一交易日 → 平今规避，延后
    )
    assert strategy.on_bar(ctx, bar_of(frame, index)) == []


def test_env_exit_on_trend_regime() -> None:
    frame = meanrev_frame()
    strategy = MeanRevStrategy(CFG, "normal")
    ctx = FakeContext(frame, label="DOWN")
    ctx.index = len(frame) - 1
    ctx.pos = SimpleNamespace(
        product="c", direction=-1, entry_price=1010.0, r_price=10.0,
        entry_trading_day=20260105, phase="INITIAL",
    )
    signals = strategy.on_bar(ctx, bar_of(frame, len(frame) - 1))
    assert len(signals) == 1 and signals[0].kind == "EXIT"


def test_truncation_invariance() -> None:
    frame = meanrev_frame()
    full = run_all(MeanRevStrategy(CFG, "normal"), FakeContext(frame), frame)
    part = frame.iloc[: len(frame) - 1]
    partial = run_all(MeanRevStrategy(CFG, "normal"), FakeContext(part), part)
    want = [s for s in full if s.bar_datetime <= int(part["datetime"].iloc[-1])]
    assert [(s.bar_datetime, s.direction) for s in partial] == [
        (s.bar_datetime, s.direction) for s in want
    ]

