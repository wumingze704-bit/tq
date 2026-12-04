"""开仓前校验管线：15 项顺序校验、占用累计与收紧项。设计 §4.5、§4.4。"""

from __future__ import annotations

from pathlib import Path

import pytest

from cta.config import load_research
from cta.models import OrderIntent
from cta.risk import (
    R_AVAILABLE,
    R_HEAT,
    R_HOLIDAY,
    R_LOT_MARGIN,
    R_MARGIN_TOTAL,
    R_MARKET,
    R_PRODUCT_LOCK,
    R_RISK_MONEY,
    R_ROLL,
    R_SECTOR,
    R_SLOTS,
    R_STOP_DIST,
    R_STRATEGY_SLOTS,
    R_SYSTEM,
    R_UNIVERSE,
    OrderFacts,
    Reservation,
    RiskContext,
    RiskEngine,
    RiskState,
)

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
ENGINE = RiskEngine(CFG)

UNIVERSE = {name: "ACTIVE" for name in ("FG", "SA", "MA", "TA", "rb", "c", "m", "SR", "y")}


def intent(product: str = "FG", direction: int = 1, intent_id: str = "A:FG:1:1:ENTRY") -> OrderIntent:
    return OrderIntent(
        intent_id=intent_id,
        product=product,
        symbol=f"CZCE.{product}509",
        action="OPEN",
        direction=direction,
        ref_price=1400.0,
        stop_dist=12.0,
        strategy=intent_id.split(":", 1)[0],
        scale="normal",
        risk_period="1h",
        risk_atr=12.0,
        ladder_step=None,
        reason="test",
    )


def facts(**overrides) -> OrderFacts:
    base = dict(
        product="FG",
        strategy="A",
        direction=1,
        price=1400.0,
        stop_dist=12.0,
        atr_1h=6.0,
        price_tick=1.0,
        multiplier=20.0,
        margin_est=3360.0,
        open_fee=2.0,
        close_fee=2.0,
        close_today_fee=2.0,
    )
    base.update(overrides)
    return OrderFacts(**base)


def context(state: RiskState | None = None, **overrides) -> RiskContext:
    base = dict(
        state=state if state is not None else RiskState(equity=30000.0),
        universe=UNIVERSE,
        strategy_max_slots={"A": 2, "B": 2, "C": 1, "D": 1},
    )
    base.update(overrides)
    return RiskContext(**base)


def held(product: str, strategy: str = "A", direction: int = 1) -> Reservation:
    return Reservation(f"{strategy}:{product}:held", product, strategy, direction, 3360.0, 284.0)


def test_valid_intent_passes_and_reserves() -> None:
    ctx = context()
    result = ENGINE.check(intent(), facts(), ctx)
    assert result.ok is True and result.reason is None
    # risk_money = (12 + 2 × 1) × 20 + (2 + 2) = 284
    assert result.risk_money == pytest.approx(284.0)
    assert result.margin_est == pytest.approx(3360.0)
    assert ctx.state.pending_margin == pytest.approx(3360.0)
    assert ctx.state.heat_money == pytest.approx(284.0)
    assert ctx.state.strategy_slots == {"A": 1}


def test_check1_system_state_rejects() -> None:
    assert ENGINE.check(intent(), facts(), context(paused=True)).reason == f"{R_SYSTEM}:pause"
    assert ENGINE.check(intent(), facts(), context(guard_state="HALT_NEW")).reason == f"{R_SYSTEM}:guard_halt_new"
    assert ENGINE.check(intent(), facts(), context(fuse_global_block=True)).reason == f"{R_SYSTEM}:fuse_global"
    blocked = context(fuse_blocked_products=frozenset({"FG"}))
    assert ENGINE.check(intent(), facts(), blocked).reason == f"{R_SYSTEM}:fuse_product"
    lost = RiskState(equity=30000.0, day_loss_blocked=True)
    assert ENGINE.check(intent(), facts(), context(lost)).reason == f"{R_SYSTEM}:day_loss"
    risky = RiskState(equity=30000.0, risk_ratio=0.60)
    assert ENGINE.check(intent(), facts(), context(risky)).reason == f"{R_SYSTEM}:risk_ratio"


def test_check2_universe_rejects_non_active() -> None:
    ctx = context(universe={"FG": "WATCH"})
    assert ENGINE.check(intent(), facts(), ctx).reason == f"{R_UNIVERSE}:WATCH"
    ctx = context(universe={})
    assert ENGINE.check(intent(), facts(), ctx).reason == f"{R_UNIVERSE}:unknown"


def test_check3_product_lock() -> None:
    state = RiskState(equity=30000.0)
    state.held["FG"] = held("FG")
    assert ENGINE.check(intent(), facts(), context(state)).reason == f"{R_PRODUCT_LOCK}:held"

    state = RiskState(equity=30000.0)
    state.pending["A:FG:1:1:ENTRY"] = held("FG")
    assert ENGINE.check(intent(), facts(), context(state)).reason == f"{R_PRODUCT_LOCK}:pending"

    state = RiskState(equity=30000.0)
    state.cooldown.add("FG")
    assert ENGINE.check(intent(), facts(), context(state)).reason == f"{R_PRODUCT_LOCK}:cooldown"


def test_check4_global_slots_tier() -> None:
    state = RiskState(equity=30000.0)  # 档位 3
    for name in ("c", "MA", "rb"):
        state.held[name] = held(name)
    assert ENGINE.max_products(context(state)) == 3
    assert ENGINE.check(intent(), facts(), context(state)).reason == R_SLOTS

    rich = RiskState(equity=36000.0)  # 档位 4
    for name in ("c", "MA", "rb"):
        rich.held[name] = held(name)
    assert ENGINE.max_products(context(rich)) == 4
    assert ENGINE.check(intent(), facts(), context(rich)).ok is True


def test_check5_strategy_slots_and_allow_open() -> None:
    state = RiskState(equity=30000.0, strategy_slots={"A": 2})
    assert ENGINE.check(intent(), facts(), context(state)).reason == R_STRATEGY_SLOTS
    ctx = context(strategy_allow_open={"A": False})
    assert ENGINE.check(intent(), facts(), ctx).reason == f"{R_STRATEGY_SLOTS}:allow_open_false"


def test_check6_sector_and_cluster_limits() -> None:
    state = RiskState(equity=30000.0)
    state.held["SA"] = held("SA")
    assert ENGINE.check(intent(), facts(), context(state)).reason.startswith(f"{R_SECTOR}:cluster_limit")

    state = RiskState(equity=30000.0)
    state.held["c"] = held("c")
    state.held["m"] = held("m")
    y = OrderIntent("B:y:1:1:ENTRY", "y", "DCE.y2601", "OPEN", 1, 9200.0, 12.0,
                    strategy="B", scale="normal", risk_period="1h", risk_atr=12.0,
                    ladder_step=None, reason="test")
    assert ENGINE.check(y, facts(product="y", strategy="B"), context(state)).reason == f"{R_SECTOR}:sector_limit"


def test_check6_correlation_pair_blocks() -> None:
    # FG 与 MA 是相关对：持有 MA 时 FG 不能再开（只做两两限制）
    state = RiskState(equity=30000.0)
    state.held["MA"] = held("MA", strategy="B")
    state.strategy_slots["B"] = 1
    ctx = context(state, correlation_pairs=frozenset({frozenset(("FG", "MA"))}))
    result = ENGINE.check(intent(), facts(), ctx)
    assert result.reason.startswith(f"{R_SECTOR}:corr_pair")


def test_check7_per_lot_margin_cap() -> None:
    # L = per_lot_margin_pct × E_ref = 0.1667 × 30000 = 5001
    assert ENGINE.check(intent(), facts(margin_est=5001.5), context()).reason == R_LOT_MARGIN
    assert ENGINE.check(intent(), facts(margin_est=5000.0), context()).ok is True
    # E_ref 60,000 → L = 10,002
    wide = context(equity_ref=60000.0)
    assert ENGINE.check(intent(), facts(margin_est=9000.0), wide).ok is True


def test_check8_total_margin_target_and_hard() -> None:
    # 权益 60,000：目标 45% = 27,000，硬上限 50% = 30,000（单手保证金仍 ≤ 5,000）
    target = RiskState(equity=60000.0, used_margin=24000.0)
    # (24000 + 4000) / 60000 = 46.7% > 45%
    assert ENGINE.check(intent(), facts(margin_est=4000.0), context(target)).reason == f"{R_MARGIN_TOTAL}:target"
    hard = RiskState(equity=60000.0, used_margin=27000.0)
    # (27000 + 4000) / 60000 = 51.7% > 50%
    assert ENGINE.check(intent(), facts(margin_est=4000.0), context(hard)).reason == f"{R_MARGIN_TOTAL}:hard"


def test_check9_risk_money_cap() -> None:
    # (40 + 2) × 20 + 4 = 844 > min(600, 2%E)
    result = ENGINE.check(intent(), facts(stop_dist=40.0), context())
    assert result.reason == R_RISK_MONEY


def test_check10_heat_cap() -> None:
    state = RiskState(equity=30000.0, heat_money=2300.0)  # 2300 + 284 > 2400
    assert ENGINE.check(intent(), facts(), context(state)).reason == R_HEAT


def test_check11_stop_distance_floor() -> None:
    # 下限 = 5 跳（ATR 下限由 StopManager 的 clip 按 ATR(risk_period) 保证）
    assert ENGINE.check(intent(), facts(stop_dist=4.9), context()).reason == R_STOP_DIST
    assert ENGINE.check(intent(), facts(stop_dist=5.0), context()).ok is True
    # risk_period = h4 的策略：第 11 条仍只看跳数，ATR_r 只用于 StopManager 的 clip
    h4 = facts(stop_dist=5.0, atr_1h=40.0)
    h4_intent = OrderIntent("G:FG:1:1:ENTRY", "FG", "CZCE.FG509", "OPEN", 1, 1400.0, 5.0,
                            strategy="A", scale="normal", risk_period="h4", risk_atr=40.0,
                            ladder_step=None, reason="test")
    assert ENGINE.check(h4_intent, h4, context()).ok is True


def test_check12_market_state() -> None:
    assert ENGINE.check(intent(), facts(in_session=False), context()).reason == f"{R_MARKET}:session"
    assert ENGINE.check(intent(), facts(quote_age_s=11.0), context()).reason == f"{R_MARKET}:stale"
    assert ENGINE.check(intent(), facts(spread_ticks=3.0), context()).reason == f"{R_MARKET}:spread"
    assert ENGINE.check(intent(), facts(limit_distance_atr=1.5), context()).reason == f"{R_MARKET}:limit_distance"
    assert ENGINE.check(intent(), facts(seconds_since_open=30.0), context()).reason == f"{R_MARKET}:open_delay"
    relaxed = facts(quote_age_s=1.0, spread_ticks=1.0, limit_distance_atr=3.0, seconds_since_open=90.0)
    assert ENGINE.check(intent(), relaxed, context()).ok is True


def test_check13_and_14_roll_and_holiday() -> None:
    assert ENGINE.check(intent(), facts(roll_blocked=True), context()).reason == R_ROLL
    assert ENGINE.check(intent(), facts(holiday_blocked=True), context()).reason == R_HOLIDAY


def test_check15_available() -> None:
    # 账户口径：available 已反映冻结与在途，15500 − 3360 < 50%E
    state = RiskState(equity=30000.0, available=15500.0)
    assert ENGINE.check(intent(), facts(), context(state)).reason == f"{R_AVAILABLE}:account"
    # 账户口径通过：15500 − 3360 = 12140 ≥ 15000 不成立 → 换 20000
    ok_state = RiskState(equity=30000.0, available=20000.0)
    assert ENGINE.check(intent(), facts(), context(ok_state)).ok is True
    # 回测口径：45% 保证金上限下本项为冗余防线，占用 10000（33.3%）时通过
    state = RiskState(equity=30000.0, used_margin=10000.0)
    left = state.equity - state.occupancy() - facts().margin_est
    assert left >= CFG.settings.risk.available_min_pct * state.equity
    assert ENGINE.check(intent(), facts(), context(state)).ok is True


def test_batch_accumulates_margin_and_heat() -> None:
    ctx = context()
    first = OrderIntent("A:FG:1:1:ENTRY", "FG", "CZCE.FG509", "OPEN", 1, 1400.0, 12.0,
                        strategy="A", scale="normal", risk_period="1h", risk_atr=12.0,
                        ladder_step=None, reason="t")
    second = OrderIntent("B:MA:1:1:ENTRY", "MA", "CZCE.MA509", "OPEN", 1, 2400.0, 12.0,
                         strategy="B", scale="normal", risk_period="1h", risk_atr=12.0,
                         ladder_step=None, reason="t")
    assert ENGINE.check(first, facts(), ctx).ok is True
    assert ENGINE.check(second, facts(product="MA", strategy="B"), ctx).ok is True
    assert ctx.state.pending_margin == pytest.approx(6720.0)
    assert ctx.state.heat_money == pytest.approx(568.0)
    # 堆高 Heat 后同一批次第三笔被拒，且不占用保证金
    ctx.state.heat_money = 2200.0
    third = OrderIntent("B:rb:1:1:ENTRY", "rb", "SHFE.rb2605", "OPEN", 1, 3100.0, 12.0,
                        strategy="B", scale="normal", risk_period="1h", risk_atr=12.0,
                        ladder_step=None, reason="t")
    assert ENGINE.check(third, facts(product="rb", strategy="B"), ctx).reason == R_HEAT
    assert ctx.state.pending_margin == pytest.approx(6720.0)


def test_caution_tightens_slots_risk_and_heat() -> None:
    ctx = context(guard_state="CAUTION")
    assert ENGINE.max_products(ctx) == 2
    # caution_r_pct × E_ref = 0.0133 × 30000 = 399
    assert ENGINE.r_max(ctx) == pytest.approx(399.0)
    assert ENGINE.heat_cap(ctx) == pytest.approx(1500.0)
    # CAUTION 的 R_max=399：(18 + 2) × 20 + 4 = 404 > 399
    assert ENGINE.check(intent(), facts(stop_dist=18.0), ctx).reason == R_RISK_MONEY
    # 比例化：E_ref 缩到 20,000 时 R_max = 266
    small = context(RiskState(equity=20000.0), guard_state="CAUTION")
    assert ENGINE.r_max(small) == pytest.approx(266.0)


def test_conditional_and_overlay_slots() -> None:
    assert ENGINE.max_products(context(conditional=True)) == 2
    assert ENGINE.max_products(context(overlay_max_products=1)) == 1
    state = RiskState(equity=30000.0)
    state.held["c"] = held("c")
    ctx = context(state, overlay_max_products=1)
    assert ENGINE.check(intent(), facts(), ctx).reason == R_SLOTS


def test_release_fill_close_flow() -> None:
    ctx = context()
    order = intent()
    assert ENGINE.check(order, facts(), ctx).ok is True
    reservation = ENGINE.on_fill(ctx.state, order.intent_id, used_margin_delta=3360.0)
    assert reservation is not None and "FG" in ctx.state.held
    assert ctx.state.pending_margin == pytest.approx(0.0)
    assert ctx.state.used_margin == pytest.approx(3360.0)
    ENGINE.mark_breakeven(ctx.state, "FG")
    assert ctx.state.heat_money == pytest.approx(0.0)  # 保本后不计 Heat
    ENGINE.on_close(ctx.state, "FG", cooldown=True)
    assert "FG" not in ctx.state.held and "FG" in ctx.state.cooldown
    assert ctx.state.strategy_slots == {}


def test_release_restores_capacity() -> None:
    ctx = context()
    order = intent()
    assert ENGINE.check(order, facts(), ctx).ok is True
    ENGINE.release(ctx.state, order.intent_id)
    assert ctx.state.pending == {} and ctx.state.heat_money == pytest.approx(0.0)
    assert ENGINE.check(order, facts(), ctx).ok is True  # 释放后同品种可再次通过


def test_tier_uses_equity_ref_not_dynamic_equity() -> None:
    # 动态权益 30,000 但 E_ref 36,000 → 档位 4（比例限额统一用 E_ref，02 §4.4）
    ctx = context(RiskState(equity=30000.0), equity_ref=36000.0)
    assert ENGINE.max_products(ctx) == 4
    assert ENGINE.r_max(ctx) == pytest.approx(720.0)


def test_margin_over_cap_after_fill_warns_only() -> None:
    # 成交后实际单手保证金 > L：WARN + margin_over_cap，不平仓（02 §4.5 成交后核对）
    assert ENGINE.margin_over_cap(context(), 4200.0) is None
    warning = ENGINE.margin_over_cap(context(), 5400.0)
    assert warning is not None and warning.startswith("WARN margin_over_cap")



