"""策略 B 单元测试：日线闸门、EMA 趋势、回踩确认、入场计数、Regime 退出、无未来函数。设计 §5.4。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from cta.clock import to_ns
from cta.config import load_research
from cta.indicators import ema
from cta.models import Bar
from cta.strategies.b_pullback import PullbackStrategy

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
START = to_ns(datetime(2026, 1, 5, 9, 0))
ATR = 8.0


class FakeContext:
    """上下文替身：1h 帧、ATR、Regime、tick、持仓与日线（score 用）。"""

    def __init__(self, frame: pd.DataFrame, *, label: str = "UP", daily: pd.DataFrame | None = None) -> None:
        self.frame = frame
        self.daily = daily
        self.label = label
        self.index = 0
        self.pos = None
        self.trading_day = int(frame["trading_day"].iloc[-1])

    def bars(self, product: str, period: str, n: int) -> pd.DataFrame:
        del product
        if period == "1h":
            return self.frame.iloc[max(0, self.index + 1 - int(n)) : self.index + 1]
        if self.daily is None:
            return pd.DataFrame()
        return self.daily.iloc[-int(n) :]

    def atr(self, product: str, period: str, n: int = 20) -> float:
        del product, period, n
        return ATR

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


def make_frame(closes: list[float], *, highs=None, lows=None, opens=None) -> pd.DataFrame:
    n = len(closes)
    opens = [c for c in closes] if opens is None else opens
    highs = [c + 1.0 for c in closes] if highs is None else highs
    lows = [c - 1.0 for c in closes] if lows is None else lows
    return pd.DataFrame(
        {
            "datetime": [START + i * 3_600_000_000_000 for i in range(n)],
            "trading_day": [20260105] * n,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": list(closes),
            "volume": [100] * n,
            "open_oi": [1000] * n,
            "close_oi": [1000] * n,
            "contract": ["SHFE.rb2510"] * n,
            "atr": [ATR] * n,
            "vol_ratio": [1.0] * n,
        }
    )


def bar_of(frame: pd.DataFrame, index: int, product: str = "rb") -> Bar:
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


def pullback_frame(*, declining: bool = False, confirm: bool = True) -> pd.DataFrame:
    """构造上涨趋势后回踩 EMA20 的 1H 序列（末根为回踩确认根）。"""
    up = [1000.0 + i * 0.55 for i in range(180)]
    down = [up[-1] - (i + 1) * 0.7 for i in range(19)]
    closes = up + down + [0.0]
    if declining:
        closes = [1000.0 - i * 0.55 for i in range(len(closes))]
    frame = make_frame(closes)
    ema20 = float(np.asarray(ema(frame["close"].astype(float), 20), dtype=float)[-2])
    last = len(frame) - 1
    frame.loc[last, "low"] = ema20 - 0.2
    frame.loc[last, "open"] = ema20 + 0.5
    if confirm:
        frame.loc[last, "close"] = ema20 + 2.0
    else:
        frame.loc[last, "close"] = float(frame.loc[last - 1, "close"]) + 0.1
    frame.loc[last, "high"] = frame.loc[last, "close"] + 1.0
    return frame


def run_all(strategy: PullbackStrategy, ctx: FakeContext, frame: pd.DataFrame):
    out = []
    for index in range(len(frame)):
        ctx.index = index
        out.extend(strategy.on_bar(ctx, bar_of(frame, index)))
    return out


def test_pullback_entry_and_stop() -> None:
    frame = pullback_frame()
    ctx = FakeContext(frame)
    strategy = PullbackStrategy(CFG, "normal")
    signals = run_all(strategy, ctx, frame)
    assert len(signals) == 1
    signal = signals[0]
    assert signal.direction == 1 and signal.period == "1h"
    assert signal.stop_dist == pytest.approx(ATR)         # 原始距离过近 → 夹逼到 1×ATR 后取整
    assert signal.stop_price == pytest.approx(signal.ref_price - signal.stop_dist)
    assert 0.0 <= signal.score <= 1.0


def test_flat_regime_blocks_entries() -> None:
    frame = pullback_frame()
    ctx = FakeContext(frame, label="FLAT")
    assert run_all(PullbackStrategy(CFG, "normal"), ctx, frame) == []


def test_ema_alignment_required() -> None:
    frame = pullback_frame(declining=True)
    ctx = FakeContext(frame, label="UP")     # 日线向上但 1H 均线未多头排列
    assert run_all(PullbackStrategy(CFG, "normal"), ctx, frame) == []


def test_confirmation_window_expires() -> None:
    frame = pullback_frame(confirm=False)    # 收盘未突破前高 → 不触发
    ctx = FakeContext(frame)
    strategy = PullbackStrategy(CFG, "normal")
    assert run_all(strategy, ctx, frame) == []
    assert strategy._state("rb").machine.state in {"IDLE", "ARMED", "GATED"}


def test_max_entries_per_trend() -> None:
    frame = pullback_frame()
    ctx = FakeContext(frame)
    strategy = PullbackStrategy(CFG, "conservative")   # 保守：每段趋势 1 次
    signals = run_all(strategy, ctx, frame)
    assert len(signals) == 1
    assert strategy._state("rb").entries == 1
    extra = frame.iloc[-1].copy()
    extra["datetime"] = int(frame["datetime"].iloc[-1]) + 3_600_000_000_000
    extended = pd.concat([frame, extra.to_frame().T], ignore_index=True)
    ctx.frame = extended
    ctx.index = len(extended) - 1
    assert strategy.on_bar(ctx, bar_of(extended, len(extended) - 1)) == []


def test_regime_exit_when_flat() -> None:
    frame = pullback_frame()
    ctx = FakeContext(frame, label="FLAT")
    ctx.pos = SimpleNamespace(product="rb", direction=1, phase="INITIAL")
    strategy = PullbackStrategy(CFG, "normal")
    ctx.index = len(frame) - 1
    signals = strategy.on_bar(ctx, bar_of(frame, len(frame) - 1))
    assert len(signals) == 1 and signals[0].kind == "EXIT" and signals[0].direction == 1


def test_truncation_invariance() -> None:
    frame = pullback_frame()
    full = run_all(PullbackStrategy(CFG, "normal"), FakeContext(frame), frame)
    part = frame.iloc[: len(frame) - 3]
    partial = run_all(PullbackStrategy(CFG, "normal"), FakeContext(part), part)
    want = [s for s in full if s.bar_datetime <= int(part["datetime"].iloc[-1])]
    assert [(s.bar_datetime, s.direction, s.stop_price) for s in partial] == [
        (s.bar_datetime, s.direction, s.stop_price) for s in want
    ]


def test_shift_invariance() -> None:
    """复权 OHLC 整体加常数后信号逐条相同（设计 §5.1、规则页 K4 的平移不变性要求）。"""
    frame = pullback_frame()
    shifted = frame.assign(
        open=frame["open"] + 50.0,
        high=frame["high"] + 50.0,
        low=frame["low"] + 50.0,
        close=frame["close"] + 50.0,
    )
    base = run_all(PullbackStrategy(CFG, "normal"), FakeContext(frame), frame)
    moved = run_all(PullbackStrategy(CFG, "normal"), FakeContext(shifted), shifted)
    assert len(base) == len(moved) == 1
    assert moved[0].bar_datetime == base[0].bar_datetime
    assert moved[0].direction == base[0].direction
    assert moved[0].stop_price == pytest.approx(base[0].stop_price + 50.0)
    assert moved[0].score == pytest.approx(base[0].score)


def test_entries_reset_when_regime_leaves_trend() -> None:
    """设计 §5.4 第 6 条：Regime 由 UP 变为非 UP 时入场计数清零（经 FLAT 中断也要清零）。"""
    frame = pullback_frame()
    ctx = FakeContext(frame)
    strategy = PullbackStrategy(CFG, "normal")
    run_all(strategy, ctx, frame)
    state = strategy._state("rb")
    assert state.entries == 1                 # 本段趋势已入场 1 次

    # 同一段趋势内继续出现 UP：计数不清零
    extra = frame.iloc[-1].copy()
    extra["datetime"] = int(frame["datetime"].iloc[-1]) + 3_600_000_000_000
    extended = pd.concat([frame, extra.to_frame().T], ignore_index=True)
    ctx.frame = extended
    ctx.index = len(extended) - 1
    strategy.on_bar(ctx, bar_of(extended, len(extended) - 1))
    assert state.entries == 1

    # Regime 变为 FLAT：段趋势结束，计数清零
    ctx.label = "FLAT"
    strategy.on_bar(ctx, bar_of(extended, len(extended) - 1))
    assert state.entries == 0


