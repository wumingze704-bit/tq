"""策略接口与通用信号状态机：迁移合法性、参数加载、快照恢复、止损距离。设计 §5.1。"""

from __future__ import annotations

from pathlib import Path

import pytest

from cta.config import load_research
from cta.models import Bar, Signal
from cta.strategies.base import (
    ARMED,
    COOLDOWN,
    GATED,
    IDLE,
    IN_POSITION,
    TRIGGERED,
    InvalidTransition,
    SignalMachine,
    Strategy,
    entry_signal,
    exit_signal,
    size_stop_dist,
)

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")


def test_state_machine_lifecycle() -> None:
    machine = SignalMachine()
    assert machine.state == GATED
    assert machine.on_context(True) == IDLE
    assert machine.arm() == ARMED
    assert machine.trigger() == TRIGGERED
    assert machine.on_rejected() == IDLE
    machine.arm()
    machine.trigger()
    assert machine.on_accepted() == IN_POSITION
    assert machine.on_closed() == COOLDOWN
    assert machine.on_cooldown_end() == IDLE


def test_context_loss_returns_to_gated() -> None:
    machine = SignalMachine()
    machine.on_context(True)
    machine.arm()
    assert machine.on_context(False) == GATED
    assert machine.on_context(False) == GATED  # 幂等


def test_invalid_transition_raises() -> None:
    machine = SignalMachine()
    with pytest.raises(InvalidTransition):
        machine.arm()  # GATED 不能直接 ARMED
    machine.on_context(True)
    machine.arm()
    with pytest.raises(InvalidTransition):
        machine.on_accepted()  # 未 TRIGGERED 不能进入持仓


class DummyStrategy(Strategy):
    name = "A"

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": 300, "1d": 120}

    def on_bar(self, ctx, bar: Bar) -> list[Signal]:
        return []


def test_strategy_loads_scale_params_and_snapshot() -> None:
    strategy = DummyStrategy(CFG, "normal")
    assert strategy.params["N"] == 40  # 设计 §5.3 正常尺度
    assert strategy.params["period"] == "1h"
    strategy.machine.on_context(True)
    data = strategy.snapshot()
    other = DummyStrategy(CFG, "conservative")
    other.restore(data)
    assert other.machine.state == IDLE and other.scale == "normal"


def test_aggressive_scale_differs() -> None:
    aggressive = DummyStrategy(CFG, "aggressive")
    assert aggressive.params["N"] == 24
    conservative = DummyStrategy(CFG, "conservative")
    assert conservative.params["period"] == "h4"


def test_entry_signal_id_and_stop_distance() -> None:
    signal = entry_signal(
        strategy="A", scale="normal", product="FG", period="1h", direction=1,
        bar_datetime=123, ref_price=1400.0, atr=6.0, stop_price=1388.0, score=0.5,
    )
    assert signal.signal_id == "A:FG:123:1:ENTRY"
    assert signal.stop_dist == pytest.approx(12.0)
    assert signal.stop_price == pytest.approx(1388.0)


def test_exit_signal_has_no_stop() -> None:
    signal = exit_signal(
        strategy="B", scale="normal", product="c", period="1h", direction=-1,
        bar_datetime=456, ref_price=2500.0, atr=20.0, reason="regime_flat",
    )
    assert signal.signal_id == "B:c:456:-1:EXIT"
    assert signal.stop_price is None and signal.stop_dist is None


def test_size_stop_dist_clips_to_atr_bounds() -> None:
    # 过远 → 2 × ATR；过近 → 1 × ATR；并向上取整到跳
    assert size_stop_dist(1400.0, 1300.0, 6.0, 1.0, CFG) == pytest.approx(12.0)
    assert size_stop_dist(1400.0, 1399.5, 6.0, 1.0, CFG) == pytest.approx(6.0)
    assert size_stop_dist(1400.0, None, 6.0, 1.0, CFG) == pytest.approx(12.0)
