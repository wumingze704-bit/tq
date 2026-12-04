"""持仓止损状态机：距离约束、保本/吊灯、时间止损、节前、触发确认、换月与冷却。设计 §4.6、§6.2。"""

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
    EXIT_HOLIDAY,
    EXIT_ROLL_ABORT,
    EXIT_STOP,
    EXIT_TIME,
    INITIAL,
    PENDING_EXIT,
    ROLLING,
    TRAILING,
    ContractMeta,
    PriceSnapshot,
    StopManager,
    ceil_tick,
    clip_stop_distance,
    floor_tick,
)

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
META = ContractMeta(price_tick=1.0, multiplier=20.0, roundtrip_fee=4.0)


def intent(direction: int = 1, stop_dist: float = 12.0, risk_period: str = "1h",
           ladder_step: float | None = None) -> OrderIntent:
    return OrderIntent(
        intent_id=f"A:FG:1:{direction}:ENTRY",
        product="FG",
        symbol="CZCE.FG509",
        action="OPEN",
        direction=direction,
        ref_price=1400.0,
        stop_dist=stop_dist,
        strategy="A",
        scale="normal",
        risk_period=risk_period,
        risk_atr=12.0,
        ladder_step=ladder_step,
        reason="test",
    )


def fill(price: float = 1401.0, direction: int = 1, symbol: str = "CZCE.FG509") -> Fill:
    return Fill(
        order_id="o1",
        intent_id=f"A:FG:1:{direction}:ENTRY",
        symbol=symbol,
        direction=direction,
        offset="OPEN",
        price=price,
        volume=1,
        commission=2.0,
        trade_time=to_ns(datetime(2026, 12, 1, 9, 0)),
        trading_day=20261201,
    )


def bar(
    high: float,
    low: float,
    close: float,
    *,
    clock: str = "09:00",
    volume: int = 100,
    trading_day: int = 20261201,
    date_text: str = "2026-12-01",
) -> Bar:
    moment = datetime.fromisoformat(f"{date_text} {clock}")
    return Bar(
        product="FG",
        period="1h",
        datetime=to_ns(moment),
        trading_day=trading_day,
        open=close,
        high=high,
        low=low,
        close=close,
        volume=volume,
        open_oi=1000,
        close_oi=1100,
        contract="CZCE.FG509",
    )


def opened(
    direction: int = 1,
    price: float = 1401.0,
    *,
    risk_period: str = "1h",
    ladder_step: float | None = None,
    atr_entry: float = 6.0,
) -> tuple[StopManager, object]:
    manager = StopManager(CFG)
    pos = manager.on_fill(
        intent(direction, risk_period=risk_period, ladder_step=ladder_step),
        fill(price, direction),
        atr_entry=atr_entry,
        meta=META,
    )
    return manager, pos


def test_tick_rounding_helpers() -> None:
    assert ceil_tick(1402.2, 1.0) == 1403.0
    assert floor_tick(1402.8, 1.0) == 1402.0
    assert ceil_tick(10.02, 0.02) == pytest.approx(10.02)


def test_clip_stop_distance_bounds_and_rounding() -> None:
    stops = CFG.settings.stops  # min 1.0 × ATR、max 2.0 × ATR
    # 原始止损过远 → 截到 2 × ATR = 12
    assert clip_stop_distance(1400.0, 1350.0, 6.0, 1.0, stops) == pytest.approx(12.0)
    # 原始止损过近 → 抬到 1 × ATR = 6
    assert clip_stop_distance(1400.0, 1399.0, 6.0, 1.0, stops) == pytest.approx(6.0)
    # 未给原始止损 → 初始 2 × ATR
    assert clip_stop_distance(1400.0, None, 6.0, 1.0, stops) == pytest.approx(12.0)
    # 向上取整到跳：|1400 − 1392.3| = 7.7 → 8
    assert clip_stop_distance(1400.0, 1392.3, 6.0, 1.0, stops) == pytest.approx(8.0)


def test_on_fill_sets_initial_stop_and_r_money() -> None:
    manager, pos = opened()
    assert pos.phase == INITIAL
    assert pos.initial_stop == pytest.approx(1389.0)  # 1401 − 12
    assert pos.stop == pytest.approx(1389.0)
    assert pos.r_price == pytest.approx(12.0)
    assert pos.r_money == pytest.approx((12 + 2) * 20 + 4)  # slip_stop_ticks = 2
    assert pos.mfe_price == pytest.approx(1401.0) and pos.bars_held == 0


def test_breakeven_triggers_at_1_5r_and_rounds_up() -> None:
    manager, pos = opened()
    # MFE 1419 = entry + 18 = 1.5R；ATR_now 10 → 吊灯 1394 < 保本价，阶段停在 BREAKEVEN
    assert manager.on_bar_close(bar(1419.0, 1400.0, 1415.0), 10.0) is None
    assert pos.phase == BREAKEVEN
    # be = ceil_tick(1401 + 4/20 + 1) = 1403
    assert pos.stop == pytest.approx(1403.0)
    assert pos.bars_held == 1


def test_chandelier_uses_entry_atr_floor_and_moves_to_trailing() -> None:
    manager, pos = opened()
    manager.on_bar_close(bar(1419.0, 1400.0, 1415.0), 10.0)  # → BREAKEVEN，stop 1403
    # mfe 1440，ATR_now 极小 → 用 0.8 × 6 = 4.8；2.5 × 4.8 = 12
    manager.on_bar_close(bar(1440.0, 1410.0, 1435.0), 1.0)
    assert pos.phase == TRAILING
    assert pos.stop == pytest.approx(1428.0)


def test_stop_is_monotonic_and_never_retreats() -> None:
    manager, pos = opened()
    manager.on_bar_close(bar(1440.0, 1400.0, 1435.0), 1.0)  # 保本 + 吊灯 → 1428
    high_stop = pos.stop
    # ATR 放大使吊灯线下移（1445 − 2.5×10 = 1420），止损不得回退
    manager.on_bar_close(bar(1445.0, 1420.0, 1430.0), 10.0)
    assert pos.stop == pytest.approx(high_stop)
    assert pos.phase == TRAILING


def test_short_side_symmetry() -> None:
    manager, pos = opened(direction=-1)
    assert pos.stop == pytest.approx(1413.0)  # 1401 + 12
    manager.on_bar_close(bar(1400.0, 1383.0, 1390.0), 6.0)  # MFE 1383 = 1.5R
    # 保本价 floor_tick(1401 − 0.2 − 1) = 1399；吊灯 ceil(1383 + 2.5×6) = 1398 更有利 → TRAILING
    assert pos.phase == TRAILING
    assert pos.stop == pytest.approx(1398.0)


def test_bars_held_counts_only_bars_with_volume() -> None:
    manager, pos = opened()
    manager.on_bar_close(bar(1404.0, 1400.0, 1403.0, volume=0), 6.0)
    assert pos.bars_held == 0
    manager.on_bar_close(bar(1404.0, 1400.0, 1403.0, volume=50), 6.0)
    assert pos.bars_held == 1


def test_time_stop_exits_when_mfe_stays_below_half_r() -> None:
    manager, pos = opened()
    for index in range(18):
        result = manager.on_bar_close(bar(1404.0, 1402.0, 1403.0, clock=f"{9 + index % 6:02d}:00"), 6.0, t_bars=18)
    assert result == EXIT_TIME
    assert pos.phase == PENDING_EXIT and pos.exit_reason == EXIT_TIME
    assert pos.bars_held == 18


def test_time_stop_keeps_position_when_mfe_above_half_r() -> None:
    manager, pos = opened()
    for index in range(18):
        result = manager.on_bar_close(bar(1410.0, 1402.0, 1408.0, clock=f"{9 + index % 6:02d}:00"), 6.0, t_bars=18)
        assert result is None
    assert pos.phase in (INITIAL, BREAKEVEN, TRAILING)


def test_holiday_exit_only_for_initial_at_exit_time() -> None:
    manager, pos = opened()
    # 元旦休市 3 天；14:49 前不处理
    assert manager.on_bar_close(
        bar(1404.0, 1400.0, 1402.0, clock="11:29", trading_day=20261231, date_text="2026-12-31"),
        6.0, next_trading_day=20270104,
    ) is None
    result = manager.on_bar_close(
        bar(1404.0, 1400.0, 1402.0, clock="14:50", trading_day=20261231, date_text="2026-12-31"),
        6.0, next_trading_day=20270104,
    )
    assert result == EXIT_HOLIDAY and pos.phase == PENDING_EXIT


def test_holiday_exit_skips_breakeven_and_trailing() -> None:
    manager, pos = opened()
    pos.phase = TRAILING
    result = manager.on_bar_close(
        bar(1404.0, 1400.0, 1402.0, clock="14:50", trading_day=20261231, date_text="2026-12-31"),
        6.0, next_trading_day=20270104,
    )
    assert result is None and pos.phase == TRAILING


def test_trigger_requires_book_confirmation_when_bid_valid() -> None:
    manager, pos = opened()
    # last 触及止损但买一价仍高于止损 → 不触发，累计 3 次后直接触发
    assert manager.on_price(PriceSnapshot("FG", 1389.0, bid_price1=1392.0)) is False
    assert manager.on_price(PriceSnapshot("FG", 1388.0, bid_price1=1392.0)) is False
    assert pos.phase == INITIAL
    assert manager.on_price(PriceSnapshot("FG", 1387.0, bid_price1=1392.0)) is True
    assert pos.phase == PENDING_EXIT and pos.exit_reason == EXIT_STOP


def test_trigger_immediately_when_bid_below_stop() -> None:
    manager, pos = opened()
    assert manager.on_price(PriceSnapshot("FG", 1389.0, bid_price1=1388.0)) is True
    assert pos.exit_reason == EXIT_STOP


def test_limit_down_nan_bid_triggers() -> None:
    manager, pos = opened()
    assert manager.on_price(PriceSnapshot("FG", 1389.0, bid_price1=float("nan"), lower_limit=1380.0)) is True
    manager, pos = opened()
    assert manager.on_price(PriceSnapshot("FG", 1389.0, bid_price1=1380.0, lower_limit=1380.0)) is True


def test_no_trigger_when_last_above_stop_and_counter_resets() -> None:
    manager, pos = opened()
    assert manager.on_price(PriceSnapshot("FG", 1389.0, bid_price1=1392.0)) is False
    assert manager.on_price(PriceSnapshot("FG", 1395.0, bid_price1=1395.0)) is False  # 复位
    assert manager.on_price(PriceSnapshot("FG", 1389.0, bid_price1=1392.0)) is False
    assert pos.phase == INITIAL


def test_short_trigger_uses_ask_side() -> None:
    manager, pos = opened(direction=-1)
    assert manager.on_price(PriceSnapshot("FG", 1413.0, ask_price1=1413.0)) is True
    manager, pos = opened(direction=-1)
    assert manager.on_price(PriceSnapshot("FG", 1413.0, ask_price1=1412.0)) is False


def test_cooldown_after_stop_exit() -> None:
    manager, pos = opened()
    manager.mark_exit("FG", EXIT_STOP)
    manager.close("FG")
    assert manager.in_cooldown("A", "FG") is True
    for _ in range(int(CFG.settings.stops.cooldown_bars)):
        manager.tick_cooldown()
    assert manager.in_cooldown("A", "FG") is False


def test_roll_returns_to_phase_before_roll_and_preserves_r() -> None:
    for phase in (INITIAL, BREAKEVEN, TRAILING):
        manager, pos = opened()
        pos.phase = phase
        r_money = pos.r_money
        plan = RollPlan(
            product="FG", decided_day=20261201, execute_day=20261202,
            old="CZCE.FG509", new="CZCE.FG601", forced=False,
        )
        assert manager.start_roll(plan) is pos
        assert pos.phase == ROLLING and pos.phase_before_roll == phase
        rolled = manager.on_roll_filled(
            "FG", fill(1410.0, symbol="CZCE.FG509"), fill(1424.0, symbol="CZCE.FG601")
        )
        assert rolled is pos
        assert pos.phase == phase
        assert pos.symbol == "CZCE.FG601"
        assert pos.entry_price == pytest.approx(1415.0)
        assert pos.stop == pytest.approx(1403.0)  # 1389 + 14
        assert pos.mfe_price == pytest.approx(1415.0)
        assert pos.r_money == pytest.approx(r_money)
        assert pos.roll_count == 1


def test_roll_abort_closes_position() -> None:
    manager, pos = opened()
    manager.start_roll(
        RollPlan(product="FG", decided_day=20261201, execute_day=20261202,
                 old="CZCE.FG509", new="CZCE.FG601", forced=True)
    )
    assert manager.abort_roll("FG") == EXIT_ROLL_ABORT
    assert pos.phase == CLOSED and pos.exit_reason == EXIT_ROLL_ABORT


# -- 第二代：risk_period = h4 与阶梯止损（任务 2 c7、设计 §4.6） ----------------

def test_clip_uses_risk_period_atr_for_h4() -> None:
    stops = CFG.settings.stops
    # risk_period = h4 时 ATR_r = ATR(h4,20)：未给 stop_raw → 2 × 20 = 40
    assert clip_stop_distance(1400.0, None, 20.0, 1.0, stops) == pytest.approx(40.0)
    # 原始止损过近 → 抬到 1 × ATR(h4) = 20
    assert clip_stop_distance(1400.0, 1395.0, 20.0, 1.0, stops) == pytest.approx(20.0)


def test_h4_atr_now_updates_only_on_h4_settlement() -> None:
    manager, pos = opened(risk_period="h4", atr_entry=6.0)
    # 1H 根结算（非 H4 结算）：ATR_r_now 沿用入场值 6 → 吊灯 floor(1419 − 2.5×6) = 1404
    manager.on_bar_close(bar(1419.0, 1400.0, 1415.0), 1.0, atr_updated=False)
    assert pos.phase == TRAILING
    assert pos.stop == pytest.approx(1404.0)
    # H4 结算：ATR_r_now 更新为 1.0 → 下限 max(1.0, 0.8×6=4.8) → 1420 − 12 = 1408
    manager.on_bar_close(bar(1420.0, 1400.0, 1415.0), 1.0, atr_updated=True)
    assert pos.stop == pytest.approx(1408.0)


def test_ladder_not_effective_before_breakeven() -> None:
    manager, pos = opened(ladder_step=6.0)
    # MFE 17.9 = 1.49R < 1.5R：仍在 INITIAL，即使 k = floor(17.9/6) = 2 也不生效
    manager.on_bar_close(bar(1418.9, 1400.0, 1410.0), 1000.0)
    assert pos.phase == INITIAL
    assert pos.ladder_stop is None
    assert pos.stop == pytest.approx(1389.0)


def test_ladder_k1_not_effective_k2_moves_stop() -> None:
    manager, pos = opened(ladder_step=12.0)
    # MFE 20 = 1.67R → BREAKEVEN；k = floor(20/12) = 1 → 阶梯不生效
    manager.on_bar_close(bar(1421.0, 1400.0, 1415.0), 1000.0)
    assert pos.phase == BREAKEVEN
    assert pos.ladder_stop is None
    assert pos.stop == pytest.approx(1403.0)
    # MFE 24 → k = 2 → ladder = 1401 + (2−1)×12 = 1413
    manager.on_bar_close(bar(1425.0, 1410.0, 1420.0), 1000.0)
    assert pos.ladder_stop == pytest.approx(1413.0)
    assert pos.stop == pytest.approx(1413.0)
    # 阶梯只前进：MFE 35 时 k 仍为 2，止损不回退
    manager.on_bar_close(bar(1436.0, 1420.0, 1430.0), 1000.0)
    assert pos.stop == pytest.approx(1413.0)
    # MFE 36 → k = 3 → ladder = 1401 + 2×12 = 1425
    manager.on_bar_close(bar(1437.0, 1425.0, 1435.0), 1000.0)
    assert pos.stop == pytest.approx(1425.0)


def test_ladder_shifts_with_roll() -> None:
    manager, pos = opened(ladder_step=12.0)
    manager.on_bar_close(bar(1425.0, 1410.0, 1420.0), 1000.0)
    assert pos.ladder_stop == pytest.approx(1413.0)
    manager.start_roll(
        RollPlan(product="FG", decided_day=20261201, execute_day=20261202,
                 old="CZCE.FG509", new="CZCE.FG601", forced=False)
    )
    manager.on_roll_filled(
        "FG", fill(1410.0, symbol="CZCE.FG509"), fill(1424.0, symbol="CZCE.FG601")
    )
    assert pos.ladder_stop == pytest.approx(1427.0)
    assert pos.stop == pytest.approx(1427.0)


