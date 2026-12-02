"""策略 A 单元测试：阈值、状态迁移、止损与 score、无未来函数、H4 结算边界。设计 §5.3。"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from cta.clock import to_ns
from cta.config import load_research
from cta.models import Bar
from cta.strategies.a_breakout import BreakoutStrategy

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
START = to_ns(datetime(2026, 1, 5, 9, 0))


class FakeContext:
    """只读上下文替身（设计 §2.6）：1h/h4 帧、ATR、Regime、量能与 tick 全部可控。"""

    def __init__(
        self,
        frame: pd.DataFrame,
        *,
        atr_1h: float = 5.0,
        tick: float = 0.5,
        label: str = "UP",
        vol: float = 2.0,
        h4: pd.DataFrame | None = None,
    ) -> None:
        self.frame = frame
        self.h4 = h4
        self.atr_1h = atr_1h
        self.tick = tick
        self.label = label
        self.vol = vol
        self.index = 0
        self.pos = None
        self.trading_day = int(frame["trading_day"].iloc[-1])

    def bars(self, product: str, period: str, n: int) -> pd.DataFrame:
        del product
        if period == "1h":
            return self.frame.iloc[max(0, self.index + 1 - int(n)) : self.index + 1]
        return pd.DataFrame() if self.h4 is None else self.h4

    def atr(self, product: str, period: str, n: int = 20) -> float:
        del product, period, n
        return self.atr_1h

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
        return self.tick

    def position(self, strategy: str, product: str):
        del strategy, product
        return self.pos

    def term(self, product: str) -> float | None:
        del product
        return None


def make_frame(
    closes: list[float],
    *,
    atr: list[float] | None = None,
    volumes: list[float] | None = None,
    oi: list[float] | None = None,
    contracts: list[str] | None = None,
    half_range: float = 0.5,
) -> pd.DataFrame:
    n = len(closes)
    atr = [6.0] * n if atr is None else atr
    volumes = [100.0] * n if volumes is None else volumes
    oi = [1000.0 + 10.0 * i for i in range(n)] if oi is None else oi
    contracts = ["CZCE.FG509"] * n if contracts is None else contracts
    return pd.DataFrame(
        {
            "datetime": [START + i * 3_600_000_000_000 for i in range(n)],
            "trading_day": [20260105] * n,
            "open": [c - half_range / 2 for c in closes],
            "high": [c + half_range for c in closes],
            "low": [c - half_range for c in closes],
            "close": list(closes),
            "volume": volumes,
            "open_oi": oi,
            "close_oi": oi,
            "contract": contracts,
            "atr": atr,
            "vol_ratio": [1.0] * n,
        }
    )


def test_not_against_rejects_missing_regime() -> None:
    """Regime 缺失（预热不足）时 not_against 必须拒绝两个方向；off 不受影响。"""
    assert BreakoutStrategy._direction_allowed("not_against", "") == (False, False)
    assert BreakoutStrategy._direction_allowed("same", "") == (False, False)
    assert BreakoutStrategy._direction_allowed("off", "") == (True, True)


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


def run_all(strategy: BreakoutStrategy, ctx: FakeContext, frame: pd.DataFrame, start: int = 0):
    out = []
    for index in range(start, len(frame)):
        ctx.index = index
        out.extend(strategy.on_bar(ctx, bar_of(frame, index)))
    return out


def breakout_frame(
    n: int = 160, *, last_close: float = 1005.0, last_atr: float = 10.0, last_volume: float = 100.0
) -> pd.DataFrame:
    closes = [1000.0] * n
    closes[-1] = last_close
    atr = [6.0] * n
    atr[-1] = last_atr
    volumes = [100.0] * n
    volumes[-1] = last_volume
    return make_frame(closes, atr=atr, volumes=volumes)

def test_volatility_gate_blocks_entry() -> None:
    frame = breakout_frame(last_atr=6.0)      # ATR == SMA(ATR) → 1.1 × 闸门不通过
    ctx = FakeContext(frame)
    strategy = BreakoutStrategy(CFG, "normal")
    assert run_all(strategy, ctx, frame) == []
    assert strategy._state("FG").machine.state == "GATED"


def test_entry_signal_vol_delta_stop_and_score() -> None:
    frame = breakout_frame()
    ctx = FakeContext(frame, atr_1h=5.0, tick=0.5, vol=2.0)
    strategy = BreakoutStrategy(CFG, "normal")
    signals = run_all(strategy, ctx, frame)
    assert len(signals) == 1
    signal = signals[0]
    assert signal.strategy == "A" and signal.product == "FG" and signal.period == "1h"
    assert signal.direction == 1
    assert signal.ref_price == pytest.approx(1005.0)
    # stop_raw = max(close − 2×ATR, mid) = max(995, 1000) = 1000 → 距离 5（夹逼 [5, 10]）
    assert signal.stop_dist == pytest.approx(5.0)
    assert signal.stop_price == pytest.approx(1000.0)
    expected_score = min(1.0, (1005.0 - 1000.5) / 10.0) * 0.5 + 0.5
    assert signal.score == pytest.approx(expected_score)


def test_volume_filter_keeps_armed_without_entry() -> None:
    frame = breakout_frame()
    ctx = FakeContext(frame, vol=1.0)        # m_vol = 1.3
    strategy = BreakoutStrategy(CFG, "normal")
    assert run_all(strategy, ctx, frame) == []
    assert strategy._state("FG").machine.state == "ARMED"


def test_regime_filter_blocks_counter_trend_long() -> None:
    frame = breakout_frame()
    ctx = FakeContext(frame, label="DOWN")   # 正常尺度 not_against：多头被拒、空头允许
    assert run_all(BreakoutStrategy(CFG, "normal"), ctx, frame) == []
    conservative = BreakoutStrategy(CFG, "conservative")
    flat_ctx = FakeContext(frame, label="FLAT")   # 保守 same：FLAT 双向都拒
    assert run_all(conservative, flat_ctx, frame) == []


def test_oi_filter_fails_across_contract_change() -> None:
    strategy = BreakoutStrategy(CFG, "normal")
    frame = breakout_frame()
    contracts = ["CZCE.FG509"] * (len(frame) - 1) + ["CZCE.FG601"]
    crossed = frame.assign(contract=contracts)
    assert strategy._oi_ok(crossed, 0.0) is False
    assert strategy._oi_ok(frame, 0.0) is True


def test_cooldown_requires_close_back_inside_channel() -> None:
    from types import SimpleNamespace

    frame = breakout_frame()
    ctx = FakeContext(frame)
    strategy = BreakoutStrategy(CFG, "normal")
    assert run_all(strategy, ctx, frame)
    state = strategy._state("FG")
    assert state.machine.state == "TRIGGERED"
    state.machine.on_accepted()
    strategy.on_position_closed(SimpleNamespace(product="FG", direction=1))
    assert state.machine.state == "COOLDOWN" and state.need_reset == 1

    tail = make_frame([1006.0, 1000.0], atr=[10.0, 10.0])
    tail["datetime"] = [int(frame["datetime"].iloc[-1]) + 3_600_000_000_000 * k for k in (1, 2)]
    extended = pd.concat([frame, tail], ignore_index=True)
    ctx.frame = extended
    ctx.index = len(frame)                      # 仍在通道上方 → 保持冷却
    assert strategy.on_bar(ctx, bar_of(extended, len(frame))) == []
    assert state.machine.state == "COOLDOWN"
    ctx.index = len(frame) + 1                  # close 回到通道内 → 冷却结束
    strategy.on_bar(ctx, bar_of(extended, len(frame) + 1))
    assert state.machine.state in {"IDLE", "GATED"}


def test_truncation_invariance() -> None:
    closes = [1000.0] * 120 + [1015.0] + [1000.0] * 29 + [1020.0] + [1000.0] * 9
    atr = [6.0] * len(closes)
    atr[120] = 10.0
    atr[150] = 10.0
    frame = make_frame(closes, atr=atr)
    full = run_all(BreakoutStrategy(CFG, "normal"), FakeContext(frame), frame)
    assert len(full) == 2
    for cut in (130, 155):
        part = frame.iloc[:cut]
        signals = run_all(BreakoutStrategy(CFG, "normal"), FakeContext(part), part)
        want = [s for s in full if s.bar_datetime <= int(part["datetime"].iloc[-1])]
        assert [(s.bar_datetime, s.direction, s.stop_price) for s in signals] == [
            (s.bar_datetime, s.direction, s.stop_price) for s in want
        ]


def test_shift_invariance() -> None:
    frame = breakout_frame()
    shifted = frame.assign(
        open=frame["open"] + 50.0,
        high=frame["high"] + 50.0,
        low=frame["low"] + 50.0,
        close=frame["close"] + 50.0,
    )
    base = run_all(BreakoutStrategy(CFG, "normal"), FakeContext(frame), frame)
    moved = run_all(BreakoutStrategy(CFG, "normal"), FakeContext(shifted), shifted)
    assert len(base) == len(moved) == 1
    assert moved[0].direction == base[0].direction
    assert moved[0].bar_datetime == base[0].bar_datetime
    assert moved[0].stop_price == pytest.approx(base[0].stop_price + 50.0)
    assert moved[0].score == pytest.approx(base[0].score)


def _h4_frame(days: int = 40) -> pd.DataFrame:
    moments = []
    for day in range(days):
        base = datetime(2026, 1, 5) + timedelta(days=day)
        for hour, minute in ((21, 0), (9, 0), (13, 30)):
            moments.append(base.replace(hour=hour, minute=minute))
    n = len(moments)
    closes = [1000.0] * n
    closes[-1] = 1010.0
    atr = [6.0] * n
    atr[-1] = 10.0
    volumes = [100.0] * n
    volumes[-1] = 300.0
    oi = [1000.0 + 10.0 * i for i in range(n)]
    return pd.DataFrame(
        {
            "datetime": [to_ns(m) for m in moments],
            "available_from": [to_ns(m + timedelta(hours=3)) for m in moments],
            "trading_day": [int(m.strftime("%Y%m%d")) for m in moments],
            "open": closes,
            "high": [c + 0.5 for c in closes],
            "low": [c - 0.5 for c in closes],
            "close": closes,
            "volume": volumes,
            "open_oi": oi,
            "close_oi": oi,
            "contract": ["CZCE.FG509"] * n,
            "atr": atr,
        }
    )


def test_h4_scale_only_signals_on_group_close() -> None:
    h4 = _h4_frame()
    frame = breakout_frame()
    ctx = FakeContext(frame, h4=h4, atr_1h=5.0, tick=1.0, label="UP")
    strategy = BreakoutStrategy(CFG, "conservative")
    mid = int(h4["available_from"].iloc[-2])
    last = int(h4["available_from"].iloc[-1])
    assert strategy.on_bar(ctx, replace(bar_of(frame, 0), datetime=mid)) == []
    signals = strategy.on_bar(ctx, replace(bar_of(frame, 0), datetime=last))
    assert len(signals) == 1
    assert signals[0].period == "h4" and signals[0].direction == 1


