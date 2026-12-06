"""执行状态机（Executor）与换月两腿（RollExecutor）的离线测试：设计 §6.1、§6.2。

全部使用替身 Gateway 与可注入时钟，不连接 TqSdk 与网络（规则页第五节第 2 条）。
覆盖：对手价与 tick 取整、开仓偏离放弃、超时先撤单后追价、追价 3 次放弃、`FINISHED` 但
`volume_left > 0` 判未成交、超时不等于撤单、SHFE 平今/平昨、幂等与重启接管、封板不撤单、
ORDER_RATE 只计开仓、dry-run 不报单、换月两腿与止损平移、风控复核失败只平不开、新腿放弃。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cta.config import load_research
from cta.data.roll import RollConfig, roll_plan
from cta.execution import (
    ABANDONED,
    CANCELING,
    FILLED,
    SENT,
    Executor,
    OrderSnapshot,
    QuoteSnapshot,
    RollExecutor,
    TradeRecord,
    choose_offset,
    clamp_price,
    classify_intent,
    deterministic_order_id,
    deviation_exceeded,
    locked_against,
    round_to_tick,
)
from cta.fuse import CircuitBreaker
from cta.models import Fill, OrderIntent, PositionState, RollPlan
from cta.stops import CLOSED, EXIT_ROLL_ABORT, INITIAL, ROLLING, StopManager

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
SYMBOL = "SHFE.rb2601"
NEW_SYMBOL = "SHFE.rb2605"
TICK = 1.0
DAY = 20260105


class Clock:
    """可注入时钟（秒）。"""

    def __init__(self, start: float = 0.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t


class FakeGateway:
    """撮合端替身：记录报单/撤单，订单状态由测试显式推进。"""

    def __init__(self) -> None:
        self.quotes: dict[str, QuoteSnapshot] = {}
        self.orders: dict[str, OrderSnapshot] = {}
        self.inserts: list[dict] = []
        self.cancels: list[str] = []

    def quote(self, symbol: str) -> QuoteSnapshot | None:
        return self.quotes.get(symbol)

    def send_order(self, *, symbol, direction, offset, limit_price, volume, order_id) -> str:
        self.inserts.append(
            {
                "symbol": symbol,
                "direction": int(direction),
                "offset": offset,
                "limit_price": float(limit_price),
                "volume": int(volume),
                "order_id": order_id,
            }
        )
        self.orders[order_id] = OrderSnapshot(order_id=order_id, status="ALIVE", volume_left=int(volume))
        return order_id

    def revoke_order(self, *, order_id: str, symbol: str) -> bool:
        del symbol
        self.cancels.append(order_id)
        return True

    def order_state(self, order_id: str) -> OrderSnapshot | None:
        return self.orders.get(order_id)

    # -- 测试工具 -----------------------------------------------------------
    def fill(self, order_id: str, price: float, *, commission: float = 0.0) -> None:
        self.orders[order_id] = OrderSnapshot(
            order_id=order_id,
            status="FINISHED",
            volume_left=0,
            trades=(
                TradeRecord(
                    price=float(price), volume=1, commission=float(commission), trade_time=1, trading_day=DAY
                ),
            ),
        )

    def cancel_confirm(self, order_id: str, *, last_msg: str = "") -> None:
        """柜台确认撤单：FINISHED 且 volume_left > 0、无成交明细（设计 §6.1）。"""
        self.orders[order_id] = OrderSnapshot(order_id=order_id, status="FINISHED", volume_left=1, last_msg=last_msg)


def quote(
    symbol: str = SYMBOL,
    *,
    last: float = 100.0,
    bid: float | None = 99.0,
    ask: float | None = 101.0,
    upper: float | None = 110.0,
    lower: float | None = 90.0,
    tick: float | None = TICK,
) -> QuoteSnapshot:
    return QuoteSnapshot(symbol, last, bid, ask, upper, lower, tick, DAY)


def intent(
    action: str = "OPEN",
    *,
    direction: int = 1,
    ref: float = 100.0,
    stop_dist: float = 5.0,
    reason: str = "",
    strategy: str = "A",
    symbol: str = SYMBOL,
    product: str = "rb",
    tag: str = "1",
) -> OrderIntent:
    return OrderIntent(
        intent_id=f"{strategy}:{product}:{tag}:{direction}:{action}:{reason}",
        product=product,
        symbol=symbol,
        action=action,
        direction=int(direction),
        ref_price=float(ref),
        stop_dist=float(stop_dist),
        strategy=strategy,
        scale="normal",
        risk_period="1h",
        risk_atr=4.0,
        ladder_step=None,
        reason=reason,
    )


def executor(gateway: FakeGateway, clock: Clock | None = None, **kwargs) -> Executor:
    return Executor(CFG, gateway, clock=clock or Clock(), **kwargs)


def position(
    *,
    phase: str = INITIAL,
    direction: int = 1,
    entry: float = 100.0,
    stop: float = 95.0,
) -> PositionState:
    return PositionState(
        product="rb",
        symbol=SYMBOL,
        strategy="A",
        scale="normal",
        direction=int(direction),
        volume=1,
        entry_price=float(entry),
        entry_time=1,
        entry_trading_day=DAY - 1,
        entry_atr=4.0,
        initial_stop=float(stop),
        stop=float(stop),
        risk_period="1h",
        ladder_step=None,
        ladder_stop=None,
        r_price=5.0,
        r_money=1000.0,
        mfe_price=float(entry) + 1.0,
        mae_price=float(entry) - 1.0,
        bars_held=3,
        phase=phase,
        phase_before_roll="",
        signal_id="sig",
    )


# ---------------------------------------------------------------------------
# 口径工具
# ---------------------------------------------------------------------------
def test_round_to_tick_and_clamp() -> None:
    assert round_to_tick(101.24, 0.2) == pytest.approx(101.2)
    assert round_to_tick(101.31, 0.2) == pytest.approx(101.4)
    assert round_to_tick(101.31, None) == pytest.approx(101.31)
    assert clamp_price(120.0, 90.0, 110.0) == pytest.approx(110.0)
    assert clamp_price(80.0, 90.0, 110.0) == pytest.approx(90.0)


def test_choose_offset_shfe_today_and_other_exchanges() -> None:
    assert choose_offset("SHFE.rb2601", volume_today=1, volume_his=0) == "CLOSETODAY"
    assert choose_offset("INE.sc2601", volume_today=1) == "CLOSETODAY"
    assert choose_offset("SHFE.rb2601", volume_his=1) == "CLOSE"
    assert choose_offset("DCE.c2701", volume_today=1) == "CLOSE"


def test_classify_intent_kinds() -> None:
    assert classify_intent(intent("OPEN")) == "OPEN"
    assert classify_intent(intent("CLOSE", strategy="STOP", reason="STOP")) == "STOP"
    assert classify_intent(intent("CLOSE", reason="ROLL")) == "ROLL"
    assert classify_intent(intent("CLOSE", reason="STRATEGY")) == "EXIT"


def test_deviation_exceeded_needs_positive_atr() -> None:
    assert deviation_exceeded(110.0, 100.0, 4.0, 0.5) is True
    assert deviation_exceeded(101.0, 100.0, 4.0, 0.5) is False
    assert deviation_exceeded(110.0, 100.0, 0.0, 0.5) is False


def test_locked_against_uses_order_side() -> None:
    up = quote(last=110.0, bid=110.0, ask=None, upper=110.0)
    down = quote(last=90.0, bid=None, ask=90.0, lower=90.0)
    assert locked_against(up, 1) is True      # 买入遇涨停
    assert locked_against(up, -1) is False
    assert locked_against(down, -1) is True   # 卖出遇跌停
    assert locked_against(down, 1) is False


def test_deterministic_order_id_is_stable() -> None:
    first = deterministic_order_id("A:rb:1:1:ENTRY", 1)
    assert first == deterministic_order_id("A:rb:1:1:ENTRY", 1)
    assert first.endswith("-1")
    assert len(first.split("-")[0]) == 12


# ---------------------------------------------------------------------------
# 报单与成交
# ---------------------------------------------------------------------------
def test_open_uses_opponent_price_and_tick_alignment() -> None:
    gateway = FakeGateway()
    gateway.quotes[SYMBOL] = quote(ask=101.2, bid=99.2, tick=0.2)
    ex = executor(gateway)
    order = intent("OPEN", ref=101.2)
    order_id = ex.submit(order, atr=4.0)
    assert order_id == deterministic_order_id(order.intent_id, 1)
    assert len(gateway.inserts) == 1
    sent = gateway.inserts[0]
    assert sent["offset"] == "OPEN"
    assert sent["limit_price"] == pytest.approx(101.2)
    assert sent["volume"] == 1
    assert ex.status_of(order.intent_id) == SENT


def test_entry_abandon_on_deviation() -> None:
    gateway = FakeGateway()
    gateway.quotes[SYMBOL] = quote(last=110.0)
    ex = executor(gateway)
    order = intent("OPEN", ref=100.0)
    assert ex.submit(order, atr=4.0) is None
    assert gateway.inserts == []
    assert ex.status_of(order.intent_id) == ABANDONED
    assert any(event["event"] == "ENTRY_ABANDON" for event in ex.events)


def test_data_not_ready_returns_none() -> None:
    gateway = FakeGateway()
    ex = executor(gateway)
    assert ex.submit(intent("OPEN")) is None
    assert gateway.inserts == []


def test_fill_detected_by_zero_volume_left_and_trade_records() -> None:
    gateway = FakeGateway()
    gateway.quotes[SYMBOL] = quote()
    ex = executor(gateway)
    order = intent("OPEN")
    order_id = ex.submit(order, atr=4.0)
    assert order_id is not None
    gateway.fill(order_id, 101.0, commission=1.5)
    fills = ex.on_update(1.0)
    assert len(fills) == 1
    fill = fills[0]
    assert isinstance(fill, Fill)
    assert fill.price == pytest.approx(101.0)
    assert fill.commission == pytest.approx(1.5)
    assert fill.offset == "OPEN"
    assert ex.status_of(order.intent_id) == FILLED
    assert ex.on_update(2.0) == []  # 同一成交明细只记一次


def test_finished_with_volume_left_is_not_filled() -> None:
    gateway = FakeGateway()
    gateway.quotes[SYMBOL] = quote()
    ex = executor(gateway)
    order = intent("OPEN")
    order_id = ex.submit(order, atr=4.0)
    assert order_id is not None
    gateway.orders[order_id] = OrderSnapshot(order_id=order_id, status="FINISHED", volume_left=1, trades=())
    fills = ex.on_update(1.0)
    assert fills == []
    assert ex.status_of(order.intent_id) != FILLED




def test_timeout_cancels_then_reprices_after_confirm() -> None:
    clock = Clock()
    gateway = FakeGateway()
    gateway.quotes[SYMBOL] = quote(ask=101.0, bid=99.0)
    ex = executor(gateway, clock)
    order = intent("OPEN")
    first = ex.submit(order, atr=4.0)
    assert first is not None
    clock.t = 6.0  # open_timeout_s = 5
    ex.on_update()
    assert gateway.cancels == [first]
    assert ex.status_of(order.intent_id) == CANCELING
    assert len(gateway.inserts) == 1  # 撤单确认前不重报
    gateway.cancel_confirm(first)
    ex.on_update()
    assert len(gateway.inserts) == 2
    second = gateway.inserts[1]
    assert second["order_id"] == deterministic_order_id(order.intent_id, 2)
    assert second["limit_price"] == pytest.approx(102.0)  # 每次 +1 跳
    assert ex.status_of(order.intent_id) == SENT


def test_open_abandoned_after_three_reprices() -> None:
    clock = Clock()
    gateway = FakeGateway()
    gateway.quotes[SYMBOL] = quote()
    ex = executor(gateway, clock)
    order = intent("OPEN")
    ex.submit(order, atr=4.0)
    for _ in range(4):
        order_id = ex.order_id_of(order.intent_id)
        assert order_id is not None
        gateway.cancel_confirm(order_id)
        clock.t += 1.0
        ex.on_update()
        if ex.status_of(order.intent_id) == ABANDONED:
            break
    assert ex.status_of(order.intent_id) == ABANDONED
    assert len(gateway.inserts) == 4  # 首次 + 3 次追价


def test_timeout_is_not_cancel_confirmation() -> None:
    clock = Clock()
    gateway = FakeGateway()
    gateway.quotes[SYMBOL] = quote()
    ex = executor(gateway, clock)
    order = intent("CLOSE", reason="STRATEGY")
    order_id = ex.submit(order, atr=4.0)
    assert order_id is not None
    clock.t = 6.0
    ex.on_update()
    assert ex.status_of(order.intent_id) == CANCELING
    assert len(gateway.inserts) == 1  # 柜台未确认撤单前不重报
    clock.t = 12.0
    ex.on_update()
    assert len(gateway.inserts) == 1
    assert len(gateway.cancels) == 2  # 再次发撤单请求，仍不重报


def test_stop_order_uses_extra_ticks_and_is_never_abandoned() -> None:
    clock = Clock()
    gateway = FakeGateway()
    gateway.quotes[SYMBOL] = quote(bid=99.0, ask=101.0)
    ex = executor(gateway, clock)
    stop = intent("CLOSE", direction=1, reason="STOP", strategy="STOP")
    order_id = ex.submit(stop, atr=4.0)
    assert order_id is not None
    assert gateway.inserts[-1]["limit_price"] == pytest.approx(97.0)  # 卖出平多：买一 − 2 跳
    for _ in range(10):  # 止损不放弃：反复超时撤单+确认后仍然重报
        clock.t += 4.0
        ex.on_update()
        current = ex.order_id_of(stop.intent_id)
        assert current is not None
        if ex.status_of(stop.intent_id) == CANCELING:
            gateway.cancel_confirm(current)
            ex.on_update()
    assert ex.status_of(stop.intent_id) in (SENT, CANCELING)
    assert ex.status_of(stop.intent_id) != ABANDONED


def test_stop_not_cancelled_while_limit_locked_then_reprices() -> None:
    clock = Clock()
    gateway = FakeGateway()
    gateway.quotes[SYMBOL] = quote(last=90.0, bid=None, ask=90.0, lower=90.0)  # 跌停封板
    ex = executor(gateway, clock)
    stop = intent("CLOSE", direction=1, reason="STOP", strategy="STOP")
    order_id = ex.submit(stop, atr=4.0)
    assert order_id is not None
    clock.t = 4.0
    ex.on_update()
    assert gateway.cancels == []  # 封板保持排队、不撤单
    gateway.quotes[SYMBOL] = quote(last=100.0, bid=99.0, ask=101.0)  # 对手盘恢复
    clock.t = 8.0
    ex.on_update()
    assert gateway.cancels == [order_id]
    gateway.cancel_confirm(order_id)
    ex.on_update()
    assert len(gateway.inserts) == 2  # 恢复后重报


def test_close_offset_follows_exchange_and_position_age() -> None:
    gateway = FakeGateway()
    gateway.quotes[SYMBOL] = quote()
    ex = executor(gateway)
    ex.submit(intent("CLOSE", reason="STRATEGY", tag="today"), atr=4.0, volume_today=1)
    assert gateway.inserts[-1]["offset"] == "CLOSETODAY"
    ex.submit(intent("CLOSE", reason="STRATEGY", tag="history"), atr=4.0, volume_his=1)
    assert gateway.inserts[-1]["offset"] == "CLOSE"


def test_idempotent_submit_and_adopt_after_restart() -> None:
    gateway = FakeGateway()
    gateway.quotes[SYMBOL] = quote()
    order = intent("OPEN")
    first = executor(gateway)
    order_id = first.submit(order, atr=4.0)
    assert order_id is not None
    assert first.submit(order, atr=4.0) == order_id  # 同一实例重复提交
    assert len(gateway.inserts) == 1
    restarted = executor(gateway)  # 新进程：按确定性 order_id 接管，不重复报单
    assert restarted.submit(order, atr=4.0) == order_id
    assert len(gateway.inserts) == 1
    assert any(event["event"] == "ADOPT" for event in restarted.events)


def test_assert_rejects_kq_symbol_and_bad_direction() -> None:
    gateway = FakeGateway()
    gateway.quotes["KQ.m@SHFE.rb"] = quote("KQ.m@SHFE.rb")
    ex = executor(gateway)
    with pytest.raises(AssertionError):
        ex.submit(intent("OPEN", symbol="KQ.m@SHFE.rb"), atr=4.0)
    with pytest.raises(AssertionError):
        ex.submit(intent("OPEN", direction=0), atr=4.0)


def test_order_rate_counts_only_open_orders() -> None:
    clock = Clock()
    gateway = FakeGateway()
    gateway.quotes[SYMBOL] = quote()
    fuse = CircuitBreaker(CFG)
    ex = executor(gateway, clock, fuse=fuse)
    ex.submit(intent("OPEN", tag="o"), atr=4.0)
    assert fuse._open_orders.get("rb") == 1
    clock.t = 6.0
    ex.on_update()  # 开仓超时撤单
    assert fuse._open_cancels.get("rb") == 1
    ex.submit(intent("CLOSE", reason="STOP", strategy="STOP", tag="s"), atr=4.0)
    clock.t = 10.0
    ex.on_update()  # 止损超时撤单
    assert fuse._open_orders.get("rb") == 1  # 平仓与止损不计入 ORDER_RATE
    assert fuse._open_cancels.get("rb") == 1


def test_dry_run_does_not_insert() -> None:
    gateway = FakeGateway()
    gateway.quotes[SYMBOL] = quote()
    ex = executor(gateway, dry_run=True)
    assert ex.submit(intent("OPEN"), atr=4.0) is not None
    assert gateway.inserts == []
    assert any(event["event"] == "DRY_RUN_SUBMIT" for event in ex.events)



# ---------------------------------------------------------------------------
# 换月两腿（设计 §6.2，与回测共用 `roll_plan`）
# ---------------------------------------------------------------------------
def make_plan() -> RollPlan:
    """与回测同一函数 `cta.data.roll.roll_plan` 生成的换月计划（确认 2 日、oi 比 1.1）。"""

    def daily_oi(contract: str, day: int) -> int | None:
        del day
        return 2000 if contract == NEW_SYMBOL else 1000

    plan = roll_plan(
        "rb",
        DAY - 2,
        SYMBOL,
        NEW_SYMBOL,
        daily_oi,
        forced_day=99999999,
        cfg=RollConfig(oi_ratio=1.1, confirm_days=2),
        prev_day=lambda day: day - 1,
        next_day=lambda day: day + 1,
    )
    assert plan is not None
    return plan


def roll_setup(gateway: FakeGateway, clock: Clock, *, risk_check=None):
    gateway.quotes[SYMBOL] = quote(last=100.0, bid=99.0, ask=101.0)
    gateway.quotes[NEW_SYMBOL] = quote(NEW_SYMBOL, last=104.0, bid=103.0, ask=104.0)
    ex = executor(gateway, clock)
    stops = StopManager(CFG)
    stops.positions["rb"] = position()
    roll = RollExecutor(ex, stops, risk_check=risk_check)
    return ex, stops, roll


def test_roll_two_legs_and_stop_migration() -> None:
    clock = Clock()
    gateway = FakeGateway()
    ex, stops, roll = roll_setup(gateway, clock)
    plan = make_plan()
    old_intent = roll.begin(plan, ref_price=100.0, atr=4.0, gap=3.0)
    assert old_intent == f"ROLL:rb:{plan.decided_day}:old"
    assert stops.positions["rb"].phase == ROLLING
    assert gateway.inserts[-1]["symbol"] == SYMBOL and gateway.inserts[-1]["offset"] == "CLOSE"
    assert gateway.inserts[-1]["limit_price"] == pytest.approx(99.0)  # 卖出平多：买一

    gateway.fill(gateway.inserts[-1]["order_id"], 100.5)
    fills = ex.on_update(1.0)
    assert len(fills) == 1
    roll.on_fills(fills)
    assert gateway.inserts[-1]["symbol"] == NEW_SYMBOL and gateway.inserts[-1]["offset"] == "OPEN"
    assert gateway.inserts[-1]["limit_price"] == pytest.approx(104.0)  # 买入开多：卖一
    assert roll.legs["rb"].stage == "OPEN_NEW"

    gateway.fill(gateway.inserts[-1]["order_id"], 104.2)
    fills = ex.on_update(2.0)
    assert len(fills) == 1
    roll.on_fills(fills)
    pos = stops.positions["rb"]
    shift = 104.2 - 100.5
    assert pos.symbol == NEW_SYMBOL
    assert pos.entry_price == pytest.approx(100.0 + shift)
    assert pos.stop == pytest.approx(95.0 + shift)
    assert pos.initial_stop == pytest.approx(95.0 + shift)
    assert pos.phase == INITIAL and pos.phase_before_roll == ""
    assert pos.roll_count == 1
    assert pos.r_price == pytest.approx(5.0)  # r_price / r_money 不变
    assert roll.legs["rb"].stage == "DONE"


def test_roll_risk_check_failure_only_closes() -> None:
    clock = Clock()
    gateway = FakeGateway()
    ex, stops, roll = roll_setup(gateway, clock, risk_check=lambda plan, pos: "MARGIN")
    plan = make_plan()
    roll.begin(plan, ref_price=100.0, atr=4.0)
    gateway.fill(gateway.inserts[-1]["order_id"], 100.5)
    roll.on_fills(ex.on_update(1.0))
    assert len(gateway.inserts) == 1  # 只平不开
    leg = roll.legs["rb"]
    assert leg.stage == "ABORT" and leg.abort_reason == "MARGIN"
    pos = stops.positions["rb"]
    assert pos.phase == CLOSED and pos.exit_reason == EXIT_ROLL_ABORT


def test_roll_new_leg_abandoned_aborts() -> None:
    clock = Clock()
    gateway = FakeGateway()
    ex, stops, roll = roll_setup(gateway, clock)
    plan = make_plan()
    roll.begin(plan, ref_price=100.0, atr=4.0)
    gateway.fill(gateway.inserts[-1]["order_id"], 100.5)
    roll.on_fills(ex.on_update(1.0))
    leg = roll.legs["rb"]
    assert leg.stage == "OPEN_NEW"
    roll.on_abandon(leg.new_intent_id)
    assert leg.stage == "ABORT"
    assert stops.positions["rb"].phase == CLOSED
    assert stops.positions["rb"].exit_reason == EXIT_ROLL_ABORT

