"""端到端交易路径：开仓 → 保本 → 吊灯 → 离场，以及换月 ROLLING → 原阶段。设计 §4.6、§6.2。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from cta.clock import to_ns
from cta.config import load_research
from cta.models import Bar, Fill, OrderIntent, RollPlan
from cta.stops import (
    BREAKEVEN,
    CLOSED,
    EXIT_STOP,
    INITIAL,
    PENDING_EXIT,
    TRAILING,
    ContractMeta,
    PriceSnapshot,
    StopManager,
)

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
META = ContractMeta(price_tick=1.0, multiplier=20.0, roundtrip_fee=4.0)


def bar(clock: str, high: float, low: float, close: float, *, volume: int = 100) -> Bar:
    return Bar(
        product="FG",
        period="1h",
        datetime=to_ns(datetime.fromisoformat(f"2026-12-01 {clock}")),
        trading_day=20261201,
        open=close,
        high=high,
        low=low,
        close=close,
        volume=volume,
        open_oi=1000,
        close_oi=1100,
        contract="CZCE.FG509",
    )


def position(manager: StopManager, *, risk_period: str = "1h", ladder_step: float | None = None,
             atr_entry: float = 6.0):
    intent = OrderIntent(
        intent_id="A:FG:1:1:ENTRY", product="FG", symbol="CZCE.FG509", action="OPEN",
        direction=1, ref_price=1400.0, stop_dist=12.0,
        strategy="A", scale="normal", risk_period=risk_period, risk_atr=atr_entry,
        ladder_step=ladder_step,
        reason="breakout",
    )
    fill = Fill(
        order_id="o1", intent_id=intent.intent_id, symbol="CZCE.FG509", direction=1,
        offset="OPEN", price=1401.0, volume=1, commission=2.0,
        trade_time=to_ns(datetime(2026, 12, 1, 9, 0)), trading_day=20261201,
    )
    return manager.on_fill(intent, fill, atr_entry=atr_entry, meta=META)


def test_full_path_open_breakeven_trailing_exit() -> None:
    manager = StopManager(CFG)
    pos = position(manager)

    # 第 1 根（入场根）：MFE 仅 3 点，仍为 INITIAL，止损 1389
    assert manager.on_bar_close(bar("09:00", 1404.0, 1400.0, 1403.0), 6.0) is None
    assert pos.phase == INITIAL and pos.stop == pytest.approx(1389.0)
    assert pos.bars_held == 1
    assert manager.on_price(PriceSnapshot("FG", 1402.0, bid_price1=1401.0)) is False

    # 第 2 根：MFE 1419 = 1.5R → 保本 1403（ATR_now 10 使吊灯 1394 低于保本价）
    assert manager.on_bar_close(bar("10:00", 1419.0, 1405.0, 1416.0), 10.0) is None
    assert pos.phase == BREAKEVEN and pos.stop == pytest.approx(1403.0)

    # 第 3 根：MFE 1440，ATR_now 1 → 吊灯 1428 高于保本价 → TRAILING
    assert manager.on_bar_close(bar("11:00", 1440.0, 1415.0, 1436.0), 1.0) is None
    assert pos.phase == TRAILING and pos.stop == pytest.approx(1428.0)

    # 第 4 根：价格回落但未触及 1428，止损不回退
    assert manager.on_bar_close(bar("13:30", 1435.0, 1429.0, 1430.0), 1.0) is None
    assert pos.phase == TRAILING and pos.stop == pytest.approx(1428.0)

    # 实时触发：last 1428 且买一 1427 ≤ 止损 → PENDING_EXIT / STOP
    assert manager.on_price(PriceSnapshot("FG", 1428.0, bid_price1=1427.0)) is True
    assert pos.phase == PENDING_EXIT and pos.exit_reason == EXIT_STOP

    # 平仓成交 → CLOSED 并进入冷却
    manager.close("FG")
    assert pos.phase == CLOSED
    assert manager.in_cooldown("A", "FG") is True


def test_roll_path_returns_to_breakeven_with_preserved_r() -> None:
    manager = StopManager(CFG)
    pos = position(manager)
    manager.on_bar_close(bar("09:00", 1404.0, 1400.0, 1403.0), 6.0)
    manager.on_bar_close(bar("10:00", 1419.0, 1405.0, 1416.0), 10.0)
    assert pos.phase == BREAKEVEN

    entry_stop = pos.stop
    r_money = pos.r_money
    plan = RollPlan(
        product="FG", decided_day=20261201, execute_day=20261202,
        old="CZCE.FG509", new="CZCE.FG601", forced=False,
    )
    manager.start_roll(plan)
    assert pos.phase == "ROLLING" and pos.phase_before_roll == BREAKEVEN

    old_fill = Fill("o2", plan.old, plan.old, 1, "CLOSE", 1410.0, 1, 2.0,
                    to_ns(datetime(2026, 12, 2, 10, 0)), 20261202)
    new_fill = Fill("o3", plan.new, plan.new, 1, "OPEN", 1424.0, 1, 2.0,
                    to_ns(datetime(2026, 12, 2, 10, 0)), 20261202)
    manager.on_roll_filled("FG", old_fill, new_fill)

    assert pos.phase == BREAKEVEN
    assert pos.symbol == "CZCE.FG601"
    assert pos.entry_price == pytest.approx(1415.0)
    assert pos.stop == pytest.approx(entry_stop + 14.0)
    assert pos.r_money == pytest.approx(r_money)
    assert pos.roll_count == 1
    # 换月后仍按新合约真实价格管理止损
    assert manager.on_price(PriceSnapshot("FG", pos.stop - 1, bid_price1=pos.stop - 2)) is True
    assert pos.exit_reason == EXIT_STOP


def test_h4_path_uses_risk_period_atr_and_updates_on_h4_close() -> None:
    """risk_period = h4 的端到端路径：1H 结算不改 ATR_r_now，H4 结算才更新（设计 §4.6）。"""
    manager = StopManager(CFG)
    pos = position(manager, risk_period="h4", atr_entry=6.0)
    # 1H 根：MFE 18 = 1.5R → BREAKEVEN；ATR_r_now 未更新（沿用 6）→ 吊灯 1404
    assert manager.on_bar_close(bar("09:00", 1419.0, 1400.0, 1415.0), 1.0,
                                atr_updated=False) is None
    assert pos.phase == TRAILING and pos.stop == pytest.approx(1404.0)
    # H4 结算：MFE 1420，ATR_r_now 更新为 1.0 → 吊灯 1408
    assert manager.on_bar_close(bar("10:00", 1420.0, 1410.0, 1415.0), 1.0,
                                atr_updated=True) is None
    assert pos.stop == pytest.approx(1408.0)
    # 实时触发 → PENDING_EXIT / STOP
    assert manager.on_price(PriceSnapshot("FG", 1408.0, bid_price1=1407.0)) is True
    assert pos.phase == PENDING_EXIT and pos.exit_reason == EXIT_STOP


def test_ladder_path_breakeven_then_ladder_exit() -> None:
    """带阶梯止损的端到端路径：保本前不生效 → k≥2 生效 → 止损回落后原价离场。"""
    manager = StopManager(CFG)
    pos = position(manager, ladder_step=12.0)
    # 1H：MFE 18 = 1.5R → BREAKEVEN，k = 1 → 阶梯不生效
    assert manager.on_bar_close(bar("09:00", 1419.0, 1400.0, 1416.0), 10.0) is None
    assert pos.phase == BREAKEVEN and pos.ladder_stop is None
    assert pos.stop == pytest.approx(1403.0)
    # 下一根：MFE 24 → k = 2 → ladder = 1413；即使 ATR 很大（吊灯更低）也由阶梯托底
    assert manager.on_bar_close(bar("10:00", 1425.0, 1410.0, 1420.0), 1000.0) is None
    assert pos.ladder_stop == pytest.approx(1413.0)
    assert pos.stop == pytest.approx(1413.0)
    # 回落触及阶梯止损 → PENDING_EXIT / STOP
    assert manager.on_price(PriceSnapshot("FG", 1413.0, bid_price1=1412.0)) is True
    assert pos.phase == PENDING_EXIT and pos.exit_reason == EXIT_STOP
