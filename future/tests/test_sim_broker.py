"""回测撮合逐条对应设计 §7.1「成交」「换月」：同根禁止成交、时段首根滑点、放弃、封板与平今。

第二代补充（任务 3 c8）：换月 gap 换算、开盘贴板放弃、封板 2 跳容差、阶梯止损在撮合中生效。
"""

from __future__ import annotations

from pathlib import Path

import pytest


from backtest.costs import CostModel
from cta.broker.base import ContractSpec
from cta.broker.sim import (
    ENTRY_ABANDON,
    LIMIT_BLOCKED,
    SimBroker,
    entry_fill_price,
    exit_fill_price,
    is_entry_abandoned,
    is_open_at_limit,
    limit_prices,
    stop_fill_price,
)
from cta.config import load_research
from cta.data.roll import shift_price_across_roll
from cta.models import Bar, OrderIntent
from cta.stops import BREAKEVEN, TRAILING, ContractMeta, StopManager

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
SYMBOL = "DCE.c2701"
SPEC = ContractSpec(SYMBOL, price_tick=1.0, multiplier=10.0)
DAY = 20260105
NEXT_DAY = 20260106


def broker(scenario: str = "base") -> SimBroker:
    costs = CostModel(CFG.costs, scenario, {})
    return SimBroker(CFG, costs, {SYMBOL: SPEC})


def bar_at(
    day: int,
    clock: str,
    *,
    open_: float = 100.0,
    high: float = 101.0,
    low: float = 99.0,
    close: float = 100.5,
    symbol: str = SYMBOL,
) -> Bar:
    from tests.fixtures.synth import ns

    return Bar(
        product="c",
        period="1h",
        datetime=ns(f"{day // 10000}-{(day // 100) % 100:02d}-{day % 100:02d} {clock}"),
        trading_day=int(day),
        open=float(open_),
        high=float(high),
        low=float(low),
        close=float(close),
        volume=100,
        open_oi=1000,
        close_oi=1000,
        contract=symbol,
    )


def intent(
    action: str = "OPEN",
    *,
    direction: int = 1,
    ref: float = 100.0,
    stop_dist: float = 5.0,
    ladder_step: float | None = None,
) -> OrderIntent:
    return OrderIntent(
        intent_id=f"A:c:1:{direction}:{action}",
        product="c",
        symbol=SYMBOL,
        action=action,
        direction=direction,
        ref_price=float(ref),
        stop_dist=float(stop_dist),
        strategy="A",
        scale="normal",
        risk_period="1h",
        risk_atr=float(stop_dist),
        ladder_step=ladder_step,
        reason="TEST",
    )


def test_no_same_bar_fill() -> None:
    """设计 §7.1：信号在 K 线结算时计算，下一根开盘成交，禁止同根成交。"""
    sim = broker()
    sim.submit(intent())
    assert len(sim.pending_intents()) == 1
    assert sim.on_open({}, dt=1) == []  # 该合约本根无 K 线：继续排队
    bar = bar_at(DAY, "09:00")
    fills = sim.on_open({SYMBOL: bar}, dt=bar.datetime)
    assert len(fills) == 1
    assert fills[0].trade_time == bar.datetime
    assert sim.pending_intents() == []


def test_session_open_extra_slip() -> None:
    """设计 §7.1：时段首根（21:00/09:00/13:30）开仓额外加 `slip_session_open_extra` 跳。"""
    bar = bar_at(DAY, "09:00", open_=100.0)
    base = broker()
    base.submit(intent())
    normal = base.on_open({SYMBOL: bar}, session_open=False, dt=bar.datetime)[0]
    extra = broker()
    extra.submit(intent())
    opened = extra.on_open({SYMBOL: bar}, session_open=True, dt=bar.datetime)[0]
    extra_ticks = CFG.costs.default.slip_session_open_extra
    assert opened.price - normal.price == pytest.approx(extra_ticks * SPEC.price_tick)


def test_entry_abandon_dev() -> None:
    """设计 §7.1：`|O − ref| > abandon_dev_atr × ATR` → 放弃并记 ENTRY_ABANDON。"""
    sim = broker()
    sim.submit(intent(ref=100.0), atr=2.0)
    gap = bar_at(DAY, "09:00", open_=102.0, high=103.0, low=101.0, close=102.5)
    assert sim.on_open({SYMBOL: gap}, dt=gap.datetime) == []
    assert sim.abandons[-1]["reason"] == ENTRY_ABANDON
    assert is_entry_abandoned(102.0, 100.0, 2.0, CFG.settings.execution.abandon_dev_atr)


def test_stop_gap_uses_open_price() -> None:
    """设计 §7.1：开盘已越过止损按开盘价成交。"""
    assert stop_fill_price(90.0, 95.0, +1, 2, 1.0) == pytest.approx(88.0)
    assert stop_fill_price(110.0, 105.0, -1, 2, 1.0) == pytest.approx(112.0)
    assert stop_fill_price(96.0, 95.0, +1, 0, 1.0) == pytest.approx(95.0)


def test_slip_direction() -> None:
    """滑点方向：多头开仓向上、空头开仓向下；平仓相反（设计 §7.1）。"""
    assert entry_fill_price(100.0, +1, 1, 1.0) == pytest.approx(101.0)
    assert entry_fill_price(100.0, -1, 1, 1.0) == pytest.approx(99.0)
    assert exit_fill_price(100.0, +1, 1, 1.0) == pytest.approx(99.0)
    assert exit_fill_price(100.0, -1, 1, 1.0) == pytest.approx(101.0)


def test_fill_price_uses_real_price_not_adjusted() -> None:
    """成交价取具体合约真实开盘价（设计 §3.5 第 7 条），复权价不参与成交。"""
    sim = broker()
    real_open = 1234.0
    sim.submit(intent(ref=1200.0))
    bar = bar_at(DAY, "09:00", open_=real_open, high=1240.0, low=1230.0, close=1235.0)
    fill = sim.on_open({SYMBOL: bar}, dt=bar.datetime)[0]
    assert fill.price == pytest.approx(real_open + CFG.costs.default.slip_entry_ticks * SPEC.price_tick)


def test_close_today_by_trading_day() -> None:
    """设计 §7.2：平今按 `exit.trading_day == entry.trading_day` 判定，与交易所无关。"""
    sim = broker()
    sim.submit(intent("OPEN", direction=1, ref=100.0))
    opened = bar_at(DAY, "09:00", open_=100.0)
    sim.on_open({SYMBOL: opened}, dt=opened.datetime)
    sim.submit(intent("CLOSE", direction=1, ref=100.5))
    same_day = bar_at(DAY, "10:00", open_=101.0)
    close_today = sim.on_open({SYMBOL: same_day}, dt=same_day.datetime)[0]
    assert close_today.offset == "CLOSETODAY"
    assert close_today.trading_day == DAY

    other = broker()
    other.submit(intent("OPEN", direction=1, ref=100.0))
    other.on_open({SYMBOL: opened}, dt=opened.datetime)
    other.submit(intent("CLOSE", direction=1, ref=100.5))
    next_day = bar_at(NEXT_DAY, "09:00", open_=101.0)
    close_prev = other.on_open({SYMBOL: next_day}, dt=next_day.datetime)[0]
    assert close_prev.offset == "CLOSE"


def test_limit_lock_entry_and_stop() -> None:
    """设计 §7.1：封板方向开仓放弃；止损/平仓被封则本根不成交（顺延重判）。"""
    limits = {SYMBOL: limit_prices(100.0, 0.1)}
    assert limits[SYMBOL][0] == pytest.approx(110.0) and limits[SYMBOL][1] == pytest.approx(90.0)
    locked = bar_at(DAY, "09:00", open_=110.0, high=110.0, low=110.0, close=110.0)
    sim = broker()
    sim.submit(intent(direction=1, ref=110.0))
    assert sim.on_open({SYMBOL: locked}, limits=limits, dt=locked.datetime) == []
    assert sim.abandons[-1]["reason"] == LIMIT_BLOCKED
    assert sim.stop_fill(locked, product="c", symbol=SYMBOL, direction=1, stop=105.0, limits=limits[SYMBOL]) is None
    assert sim.blocked[-1]["reason"] == LIMIT_BLOCKED


def test_holiday_exit_price_at_close() -> None:
    """设计 §4.6、§7.1：节前处理以该交易日最后一根收盘价 ∓ `slip_exit_ticks` 成交。"""
    sim = broker()
    bar = bar_at(DAY, "14:00", close=105.0)
    fill = sim.close_at_close(bar, product="c", symbol=SYMBOL, direction=1, reason="HOLIDAY")
    slip = CFG.costs.default.slip_exit_ticks * SPEC.price_tick
    assert fill.price == pytest.approx(105.0 - slip)
    assert fill.trading_day == DAY


def test_entry_bar_stop_checked() -> None:
    """设计 §4.6、§7.1：入场根即参与止损检查（成交在开盘，整根区间晚于成交）。"""
    sim = broker()
    sim.submit(intent(direction=1, ref=100.0, stop_dist=5.0))
    bar = bar_at(DAY, "09:00", open_=100.0, high=101.0, low=94.0, close=95.0)
    entry = sim.on_open({SYMBOL: bar}, dt=bar.datetime)[0]
    stop = entry.price - 5.0  # 成交定止损（设计 §4.6）
    assert bar.low <= stop
    triggered = sim.stop_fill(bar, product="c", symbol=SYMBOL, direction=1, stop=stop)
    assert triggered is not None
    slip = CFG.costs.default.slip_stop_ticks * SPEC.price_tick
    assert triggered.price == pytest.approx(stop - slip)


def test_same_bar_stop_priority() -> None:
    """设计 §7.1：同一根内同时满足止损与其他离场条件时按止损先发生处理。"""
    sim = broker()
    sim.submit(intent("OPEN", direction=1, ref=100.0, stop_dist=5.0))
    bar = bar_at(DAY, "09:00", open_=100.0, high=101.0, low=94.0, close=95.0)
    entry = sim.on_open({SYMBOL: bar}, dt=bar.datetime)[0]
    sim.submit(intent("CLOSE", direction=1, ref=95.0))
    stop = entry.price - 5.0
    assert sim.stop_fill(bar, product="c", symbol=SYMBOL, direction=1, stop=stop) is not None
    for item in sim.pending_intents():  # 止损成交后同根的平仓意图作废
        sim.cancel(item.intent_id)
    assert sim.on_open({SYMBOL: bar}, dt=bar.datetime) == []


def test_session_end_signal_fills_next_session() -> None:
    """设计 §7.1：时段末尾 K 线的信号在下一时段首根按同一规则成交或放弃。"""
    bar = bar_at(NEXT_DAY, "21:00", open_=100.4, high=101.0, low=99.0, close=100.6)
    ok = broker()
    ok.submit(intent(ref=100.0), atr=2.0)
    fill = ok.on_open({SYMBOL: bar}, session_open=True, dt=bar.datetime)[0]
    assert fill.price == pytest.approx(100.4 + 2 * SPEC.price_tick)  # 1 跳 + 时段首根额外 1 跳

    far = bar_at(NEXT_DAY, "21:00", open_=102.0, high=103.0, low=101.0, close=102.5)
    dropped = broker()
    dropped.submit(intent(ref=100.0), atr=2.0)
    assert dropped.on_open({SYMBOL: far}, session_open=True, dt=far.datetime) == []
    assert dropped.abandons[-1]["reason"] == ENTRY_ABANDON


# -- 第二代撮合补充（任务 3 c8、设计 §7.1、§6.1） -------------------------------


def test_shift_price_across_roll() -> None:
    """设计 §6.1：换月边界的旧合约价格按 gap 换算到新合约（回测与实盘共用）。"""
    assert shift_price_across_roll(100.0, 12.5) == pytest.approx(112.5)
    assert shift_price_across_roll(3000.0, -8.0) == pytest.approx(2992.0)


def test_open_at_limit_abandons_entry() -> None:
    """设计 §7.1：开仓方向开盘价距涨跌停价 ≤ `open_limit_abandon_ticks`（1）跳 → ENTRY_ABANDON。"""
    limits = {SYMBOL: limit_prices(100.0, 0.1)}  # 涨停 110 / 跌停 90
    near = bar_at(DAY, "09:00", open_=109.5, high=110.0, low=108.5, close=109.8)
    sim = broker()
    sim.submit(intent(direction=1, ref=109.0))
    assert is_open_at_limit(109.5, 1, limits[SYMBOL], SPEC.price_tick, 1)
    assert sim.on_open({SYMBOL: near}, limits=limits, dt=near.datetime) == []
    assert sim.abandons[-1]["reason"] == ENTRY_ABANDON

    # 空头：开盘贴跌停价同样放弃
    short = broker()
    short.submit(intent(direction=-1, ref=90.5))
    near_down = bar_at(DAY, "09:00", open_=90.5, high=91.5, low=90.0, close=90.2)
    assert short.on_open({SYMBOL: near_down}, limits=limits, dt=near_down.datetime) == []
    assert short.abandons[-1]["reason"] == ENTRY_ABANDON


def test_limit_lock_two_tick_tolerance() -> None:
    """设计 §7.1、§2.5：封板判定容差取 `limit_lock_tol_ticks`（2 跳），不是 1 跳。"""
    limits = {SYMBOL: limit_prices(100.0, 0.1)}
    # high == low 且距涨停价 0.4 跳 → 封板
    locked = bar_at(DAY, "09:00", open_=109.6, high=109.6, low=109.6, close=109.6)
    sim = broker()
    sim.submit(intent(direction=1, ref=109.6))
    assert sim.on_open({SYMBOL: locked}, limits=limits, dt=locked.datetime) == []
    assert sim.abandons[-1]["reason"] == LIMIT_BLOCKED
    # 距涨停价 3 跳 → 不算封板，正常成交
    free = bar_at(DAY, "09:00", open_=107.0, high=107.0, low=107.0, close=107.0)
    other = broker()
    other.submit(intent(direction=1, ref=107.0))
    fills = other.on_open({SYMBOL: free}, limits=limits, dt=free.datetime)
    assert len(fills) == 1


def test_ladder_stop_effective_in_matching() -> None:
    """设计 §4.6、§7.1：阶梯止损收紧 `pos.stop` 后，撮合按该价成交止损。"""
    sim = broker()
    entry_intent = intent(direction=1, ref=100.0, stop_dist=5.0, ladder_step=10.0)
    sim.submit(entry_intent)
    bar = bar_at(DAY, "09:00", open_=100.0, high=101.0, low=99.0, close=100.5)
    fill = sim.on_open({SYMBOL: bar}, dt=bar.datetime)[0]
    stops = StopManager(CFG)
    meta = ContractMeta(price_tick=SPEC.price_tick, multiplier=SPEC.multiplier, roundtrip_fee=3.0)
    stops.on_fill(
        entry_intent,
        fill,
        atr_entry=5.0,
        meta=meta,
        trading_day=DAY,
        strategy="A",
    )
    rise = bar_at(DAY, "10:00", open_=120.0, high=131.0, low=119.0, close=130.0)
    stops.on_bar_close(rise, 5.0)
    pos = stops.positions["c"]
    assert pos.phase in (BREAKEVEN, TRAILING)
    # entry ~101，MFE 131 → k = 3 → 阶梯止损 = entry + 2 × step（取整到跳）
    assert pos.ladder_stop == pytest.approx(121.0)
    assert pos.stop == pytest.approx(121.0)
    exit_bar = bar_at(DAY, "11:00", open_=123.0, high=124.0, low=119.0, close=120.0)
    hit = sim.stop_fill(exit_bar, product="c", symbol=SYMBOL, direction=1, stop=pos.stop)
    assert hit is not None
    slip = CFG.costs.default.slip_stop_ticks * SPEC.price_tick
    assert hit.price == pytest.approx(pos.stop - slip)


