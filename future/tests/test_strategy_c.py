"""策略 C 单元测试：压缩识别、箱体突破、量能与日线方向过滤、stop_raw、score、无未来函数。设计 §5.5。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from cta.clock import to_ns
from cta.config import load_research
from cta.models import Bar
from cta.strategies.c_squeeze import SqueezeStrategy

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
START = to_ns(datetime(2026, 1, 5, 9, 0))
ATR = 8.0


class FakeContext:
    """上下文替身：1h 帧（含 `adj`）、ATR、Regime、量能、tick 与持仓。"""

    def __init__(self, frame: pd.DataFrame, *, label: str = "UP", vol: float = 2.0) -> None:
        self.frame = frame
        self.label = label
        self.vol = vol
        self.index = 0
        self.pos = None
        self.trading_day = int(frame["trading_day"].iloc[-1])

    def bars(self, product: str, period: str, n: int) -> pd.DataFrame:
        del product
        if period != "1h":
            return pd.DataFrame()
        return self.frame.iloc[max(0, self.index + 1 - int(n)) : self.index + 1]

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
        return self.vol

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


def make_frame(closes: list[float], *, highs=None, lows=None, opens=None, adj: float = 0.0) -> pd.DataFrame:
    n = len(closes)
    opens = list(closes) if opens is None else opens
    highs = [c + 0.1 for c in closes] if highs is None else highs
    lows = [c - 0.1 for c in closes] if lows is None else lows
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
            "contract": ["DCE.v2510"] * n,
            "adj": [adj] * n,
        }
    )


def test_not_against_rejects_missing_regime() -> None:
    """Regime 缺失（预热不足）时 not_against 必须拒绝两个方向；off 不受影响。"""
    assert SqueezeStrategy._direction_allowed("not_against", "") == (False, False)
    assert SqueezeStrategy._direction_allowed("same", "") == (False, False)
    assert SqueezeStrategy._direction_allowed("off", "") == (True, True)


def bar_of(frame: pd.DataFrame, index: int, product: str = "v") -> Bar:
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


def squeeze_frame(
    *,
    compress_bars: int = 9,
    breakout: bool = True,
    breakout_close: float = 1010.0,
    adj: float = 0.0,
    offset: float = 0.0,
) -> pd.DataFrame:
    """稳定波动历史（280 根）+ 末端低波动压缩 + 可选突破根（设计 §5.5 第 1、2 条）。

    历史段振幅恒定，使 BBW 在 250 根分位窗口内保持不变（rank = 1）；压缩段把 BBW 压到
    窗口最低端（rank ≈ 压缩根数 / 250），从而 `rank ≤ q`。总长 ≥ 20（BOLL）+ 250（分位）+ L。
    """
    closes: list[float] = []
    for i in range(280):
        closes.append(1000.0 + (20.0 if i % 2 == 0 else -20.0))
    for _ in range(compress_bars):
        closes.append(1000.0)                         # 压缩段：箱体 999.9 ~ 1000.1
    highs = [c + 0.1 for c in closes]
    lows = [c - 0.1 for c in closes]
    opens = list(closes)
    if breakout:
        closes.append(breakout_close)
        highs.append(breakout_close + 0.5)
        lows.append(breakout_close - 0.5)
        opens.append(1000.0)
    frame = make_frame([c + offset for c in closes], highs=[h + offset for h in highs],
                       lows=[l + offset for l in lows], opens=[o + offset for o in opens], adj=adj)
    return frame


def run_all(strategy: SqueezeStrategy, ctx: FakeContext, frame: pd.DataFrame):
    out = []
    for index in range(len(frame)):
        ctx.index = index
        out.extend(strategy.on_bar(ctx, bar_of(frame, index)))
    return out

def test_compression_breakout_entry() -> None:
    """设计 §5.5 第 1、2、3、5、7 条：压缩 → 箱体突破 → stop_raw 取箱体下沿、score 满分。"""
    frame = squeeze_frame()
    ctx = FakeContext(frame)
    signals = run_all(SqueezeStrategy(CFG, "normal"), ctx, frame)
    assert len(signals) == 1
    signal = signals[0]
    assert signal.direction == 1 and signal.period == "1h" and signal.reason == "C_SQUEEZE_UP"
    # stop_raw = max(box_low 999.9, close − 2×ATR = 994) → 箱体下沿生效，向上取整到跳
    assert signal.stop_price == pytest.approx(999.0)
    assert signal.stop_dist == pytest.approx(signal.ref_price - signal.stop_price)
    assert signal.stop_dist >= 1.0 * ATR              # §4.6 下限：≥ 1×ATR
    # score = min(1, 突破幅度/ATR)×0.5 + min(1, vol_ratio/2)×0.5 = 0.5 + 0.5
    assert signal.score == pytest.approx(1.0)


def test_regime_same_blocks_entry_when_flat() -> None:
    """保守尺度 `regime = same`：日线 FLAT 时 GATED（设计 §5.1、§5.5 第 4 条）。"""
    frame = squeeze_frame()
    ctx = FakeContext(frame, label="FLAT")
    assert run_all(SqueezeStrategy(CFG, "conservative"), ctx, frame) == []


def test_volume_filter_blocks_entry() -> None:
    """量能 `vol_ratio ≥ 1.2`（设计 §5.5 第 3 条）。"""
    frame = squeeze_frame()
    ctx = FakeContext(frame, vol=1.0)
    assert run_all(SqueezeStrategy(CFG, "normal"), ctx, frame) == []


def test_requires_l_compressed_bars() -> None:
    """连续压缩根数不足 `L` 时不武装（设计 §5.5 第 1 条：正常尺度 L = 6）。"""
    frame = squeeze_frame(compress_bars=5, breakout=False)
    assert run_all(SqueezeStrategy(CFG, "normal"), FakeContext(frame), frame) == []


def test_invalidation_when_squeeze_releases() -> None:
    """`rank > q + 0.2` 且未触发 → 回到 IDLE（设计 §5.5 第 6 条）。"""
    frame = squeeze_frame(compress_bars=6, breakout=False)
    wide = frame.iloc[-1].copy()
    wide["datetime"] = int(frame["datetime"].iloc[-1]) + 3_600_000_000_000
    wide["open"], wide["high"], wide["low"], wide["close"] = 1070.0, 1090.0, 1060.0, 1080.0
    extended = pd.concat([frame, wide.to_frame().T], ignore_index=True)
    ctx = FakeContext(extended, vol=1.0)          # 量能不足 → 突破不成立（未触发）
    strategy = SqueezeStrategy(CFG, "normal")
    signals = run_all(strategy, ctx, extended)
    state = strategy._state("v")
    assert signals == []
    assert state.machine.state == "IDLE" and state.run == 0


def test_truncation_invariance() -> None:
    """截断末尾若干根后，历史信号逐条不变（规则页 K4、设计 §5.1）。"""
    frame = squeeze_frame()
    full = run_all(SqueezeStrategy(CFG, "normal"), FakeContext(frame), frame)
    part = frame.iloc[: len(frame) - 3]
    partial = run_all(SqueezeStrategy(CFG, "normal"), FakeContext(part), part)
    want = [s for s in full if s.bar_datetime <= int(part["datetime"].iloc[-1])]
    assert [(s.bar_datetime, s.direction, s.stop_price) for s in partial] == [
        (s.bar_datetime, s.direction, s.stop_price) for s in want
    ]


def test_shift_invariance_with_adjustment_offset() -> None:
    """复权 OHLC 与 `adj` 同时加常数（真实价格不变）→ 信号逐条相同（设计 §5.5 第 1 条）。"""
    base = squeeze_frame()
    shifted = squeeze_frame(offset=300.0, adj=300.0)
    left = run_all(SqueezeStrategy(CFG, "normal"), FakeContext(base), base)
    right = run_all(SqueezeStrategy(CFG, "normal"), FakeContext(shifted), shifted)
    assert [(s.bar_datetime, s.direction, s.stop_dist) for s in left] == [
        (s.bar_datetime, s.direction, s.stop_dist) for s in right
    ]


def test_missing_adj_column_blocks_signals() -> None:
    """BBW 分母必须是真实价格：缺 `adj` 列时不产生信号（设计 §5.5 第 1 条）。"""
    frame = squeeze_frame().drop(columns=["adj"])
    assert run_all(SqueezeStrategy(CFG, "normal"), FakeContext(frame), frame) == []

