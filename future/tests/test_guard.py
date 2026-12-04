"""账户风控状态机与净值单位、附加规则（含策略连亏与风险度降仓）。设计 §4.4、§4.7。"""

from __future__ import annotations

from pathlib import Path

import pytest

from cta.config import load_research
from cta.guard import (
    CAUTION,
    FLATTEN,
    HALT_NEW,
    LOCKED,
    NORMAL,
    AccountGuard,
)

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")


def guard(capital: float = 30000.0) -> AccountGuard:
    return AccountGuard(CFG, capital=capital)


def test_nav_units_and_deposit_continuity() -> None:
    g = guard()
    assert g.nav_value() == pytest.approx(1.0)
    g.on_equity(33000.0)  # +10%
    nav_before = g.nav_value()
    dd_before = g.drawdown()
    g.on_deposit(1000.0)  # 定投：按当时净值折算份额
    assert g.units == pytest.approx(30000.0 + 1000.0 / nav_before)
    g.on_equity(34000.0)  # 权益含入金
    assert g.nav_value() == pytest.approx(nav_before)  # 净值连续，不跳变
    assert g.drawdown() == pytest.approx(dd_before)


def test_withdraw_does_not_move_nav() -> None:
    g = guard()
    g.on_equity(31000.0)
    nav_before = g.nav_value()
    g.on_withdraw(500.0)
    g.on_equity(30500.0)
    assert g.nav_value() == pytest.approx(nav_before)


def test_caution_and_recover() -> None:
    g = guard()
    assert g.on_equity(27800.0) == CAUTION  # 回撤 7.33%
    assert g.on_equity(29000.0) == NORMAL  # 回撤 3.3% < 4%
    assert g.halt_trigger == pytest.approx(CFG.settings.guard.halt_dd)


def test_halt_new_at_twelve_percent() -> None:
    g = guard()
    assert g.on_equity(26400.0) == HALT_NEW
    assert g.allow_open() is False


def test_halt_rearm_no_oscillation() -> None:
    g = guard()
    assert g.on_equity(26400.0) == HALT_NEW  # 回撤 12%
    for _ in range(int(CFG.settings.guard.halt_cooldown_days)):
        g.on_new_day(26400.0)
    assert g.state == HALT_NEW  # 冷却够但影子累计为 0
    g.on_shadow_result(1.0)
    assert g.on_equity(26400.0) == CAUTION
    assert g.dd_resume == pytest.approx(0.12)
    assert g.halt_trigger == pytest.approx(0.17)
    # 回撤不变 → 不再次进入 HALT_NEW
    assert g.on_equity(26400.0) == CAUTION
    # 再跌 5 个点以上（回撤 17.5%）→ 重新进入 HALT_NEW
    assert g.on_equity(24750.0) == HALT_NEW


def test_manual_resume_also_rearms() -> None:
    g = guard()
    g.on_equity(26400.0)
    assert g.manual_resume() == CAUTION
    assert g.halt_trigger == pytest.approx(0.17)


def test_flatten_locked_and_manual_reset() -> None:
    g = guard()
    assert g.on_equity(24600.0) == FLATTEN  # 回撤 18%
    assert g.on_flat_done() == LOCKED
    assert g.allow_open() is False
    assert g.manual_reset() == CAUTION


def test_day_loss_lock_and_new_day_reset() -> None:
    g = guard()
    g.on_new_day(30000.0, trading_day=20261201)
    g.on_equity(29000.0)  # −3.33%
    assert g.day_loss_locked is True
    assert g.allow_open() is False
    g.on_new_day(29000.0, trading_day=20261202)
    g.on_equity(28900.0)
    assert g.day_loss_locked is False
    assert g.allow_open() is True


def test_strategy_loss_demote_pause_and_shadow_resume() -> None:
    g = guard()
    for _ in range(int(CFG.settings.guard.strategy_loss_demote)):
        g.on_trade_result("A", -1.0)
    assert "A" in g.strategy_demoted
    assert g.strategy_scale("A", "normal") == "conservative"
    for _ in range(int(CFG.settings.guard.strategy_loss_pause) - int(CFG.settings.guard.strategy_loss_demote)):
        g.on_trade_result("A", -1.0)
    assert "A" in g.strategy_paused
    assert g.strategy_allowed("A") is False
    g.on_trade_result("A", 1.0, shadow=True)
    assert "A" in g.strategy_paused
    g.on_trade_result("A", 1.0, shadow=True)  # 影子累计 +2R → 恢复
    assert "A" not in g.strategy_paused


def test_strategy_win_resets_and_new_high_clears_demotion() -> None:
    g = guard()
    g.on_trade_result("B", -1.0)
    g.on_trade_result("B", 0.5)
    assert g.strategy_losses["B"] == 0
    g.on_equity(30000.0)  # 净值处于峰值 → 新高
    assert g.strategy_demoted == set()


def test_risk_ratio_blocks_and_reduce_order() -> None:
    g = guard()
    g.on_equity(30000.0)
    g.on_risk_ratio(0.60)
    assert g.allow_open() is False
    g.on_risk_ratio(0.85)
    targets = g.reduce_targets({"FG": (-500.0, 9000.0), "MA": (-100.0, 6000.0), "c": (200.0, 3000.0)})
    assert targets == ["FG"]  # 浮亏最大者先平，平后 30% < 60%
    g.on_risk_ratio(0.50)
    assert g.reduce_targets({"FG": (-500.0, 9000.0)}) == []


def test_snapshot_contains_state_fields() -> None:
    g = guard()
    g.on_equity(27000.0)
    snap = g.snapshot()
    for key in ("state", "nav", "peak_nav", "dd", "halt_trigger", "dd_resume", "units", "risk_ratio",
                "guard_peak_nav", "guard_dd", "equity_ref", "locked_days", "flatten_events"):
        assert key in snap
    assert snap["state"] == CAUTION and snap["dd"] == pytest.approx(0.10)


# -- 第二代：E_ref、盯市、LOCKED 复位（任务 2 c8、设计 §4.4、§4.7） ---------------

def test_equity_ref_is_min_of_day_and_window_mean() -> None:
    g = guard()
    for _ in range(19):
        g.on_day_close(30000.0, trading_day=20261201)
    assert g.equity_ref() == pytest.approx(30000.0)
    # 入金日权益 31,000：均值 30,050 < 31,000 → E_ref = 30,050，不跳升
    g.on_deposit(1000.0)
    g.on_day_close(31000.0)
    assert g.equity_ref() == pytest.approx(30050.0)
    assert g.equity_ref() < 31000.0
    # 回撤时 E_ref 立即收紧
    for _ in range(20):
        g.on_day_close(24000.0)
    assert g.equity_ref() == pytest.approx(24000.0)


def test_locked_resets_after_bt_lock_days_and_keeps_performance_dd() -> None:
    g = guard()
    assert g.on_equity(24600.0) == FLATTEN          # 回撤 18%
    assert g.on_flat_done() == LOCKED
    peak_before, dd_before = g.peak_nav, g.drawdown()
    days = int(CFG.settings.guard.bt_lock_days)
    for index in range(days - 1):
        g.on_new_day(24600.0, trading_day=20270101 + index)
        assert g.state == LOCKED
    g.on_new_day(24600.0, trading_day=20270201)
    assert g.state == CAUTION
    # 绩效峰值与最大回撤不因复位而改变；风控峰值置为当时净值
    assert g.peak_nav == pytest.approx(peak_before)
    assert g.drawdown() == pytest.approx(dd_before)
    assert g.guard_peak_nav == pytest.approx(g.nav)
    assert g.flatten_events and g.flatten_events[-1]["reason"] == "SIM_RESET"


def test_manual_reset_clears_guard_peak_but_not_performance_dd() -> None:
    g = guard()
    assert g.on_equity(24600.0) == FLATTEN
    g.on_flat_done()
    assert g.manual_reset() == CAUTION
    # 复位后同一权益不再强平：风控回撤归零 → 按状态机回到 NORMAL（回撤 < recover_dd）
    assert g.on_equity(24600.0) in (CAUTION, NORMAL)
    assert g.state != FLATTEN
    assert g.drawdown() == pytest.approx(0.18)


def test_halt_recovery_requires_positive_shadow_r() -> None:
    g = guard()
    assert g.on_equity(26400.0) == HALT_NEW
    for _ in range(int(CFG.settings.guard.halt_cooldown_days)):
        g.on_new_day(26400.0)
    g.on_shadow_result(-1.0)  # 影子累计 ≤ 0R → 不恢复
    assert g.on_equity(26400.0) == HALT_NEW
    g.on_shadow_result(1.5)   # 累计 +0.5R > 0 → 恢复为 CAUTION
    assert g.on_equity(26400.0) == CAUTION
    assert g.shadow_r_total("A") == pytest.approx(0.0)

