"""订单执行状态机与换月两腿执行（Executor、RollExecutor）。

设计 §6.1 订单执行、§6.2 主力自动换月。本模块不导入 tqsdk：撮合端通过 `Gateway` 协议注入
（实盘由 `cta.broker.tq.TqBroker` 实现，离线测试用替身），因此状态机可在无网络的测试中逐条验证。

要点（设计 §6.1）：
- 只用 `insert_order` / `cancel_order`（网关方法名为 `send_order` / `revoke_order`），不使用 `TargetPosTask`；
- 成交以 `volume_left == 0` 与 `trade_records` 判定，`status == "FINISHED"` 且 `volume_left > 0` 视为未成交；
- 撤单以柜台订单状态为准，`wait_update` 超时不等于已撤单；
- `order_id = f"{sha1(intent_id)[:12]}-{attempt}"`，重启后按该 `order_id` 查询、不重复报单；
- 报单价格为对手价、按 `price_tick` 取整并夹在涨跌停之间；止损顺价 `stop_extra_ticks` 跳；
- 开仓在现价偏离 `ref_price` 超过 `abandon_dev_atr × ATR` 时放弃；止损与平仓不放弃；
- 涨跌停封板时保持排队、不撤单，对手盘恢复后重报；
- 只有开仓报单与开仓撤单计入 ORDER_RATE（`cta.fuse.CircuitBreaker.on_order/on_cancel`）。
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Callable, Protocol

from cta.config import Config
from cta.data.roll import shift_price_across_roll
from cta.models import Fill, OrderIntent, PositionState, RollPlan

# -- 订单状态（设计 §6.1 状态图） ---------------------------------------------
NEW = "NEW"
SENT = "SENT"
CANCELING = "CANCELING"
REPRICE = "REPRICE"
FILLED = "FILLED"
ABANDONED = "ABANDONED"
REJECTED = "REJECTED"

#: 仍在途（需要对账或推进）的状态。
ACTIVE_STATES: tuple[str, ...] = (NEW, SENT, CANCELING, REPRICE)

# -- 委托类别（决定报价、超时与放弃规则） -------------------------------------
KIND_OPEN = "OPEN"
KIND_EXIT = "EXIT"
KIND_STOP = "STOP"
KIND_ROLL = "ROLL"

# -- 平仓 offset（设计 §6.1） -------------------------------------------------
OFFSET_OPEN = "OPEN"
OFFSET_CLOSE = "CLOSE"
OFFSET_CLOSE_TODAY = "CLOSETODAY"
TODAY_FIRST_EXCHANGES: tuple[str, ...] = ("SHFE", "INE")

#: 柜台订单的终态（TqSdk：`ALIVE` / `FINISHED`）。
DEAD_STATUSES: tuple[str, ...] = ("FINISHED", "REJECTED", "CANCELLED", "已撤", "废单")


# ---------------------------------------------------------------------------
# 口径工具
# ---------------------------------------------------------------------------
def deterministic_order_id(intent_id: str, attempt: int) -> str:
    """确定性 `order_id`（设计 §6.1 幂等）：`sha1(intent_id)[:12]-attempt`。"""
    digest = hashlib.sha1(str(intent_id).encode("utf-8")).hexdigest()[:12]
    return f"{digest}-{int(attempt)}"


def classify_intent(intent: OrderIntent) -> str:
    """委托类别：OPEN / STOP / ROLL / EXIT（设计 §6.1 报价与放弃规则表）。"""
    if str(intent.action).upper() == "OPEN":
        return KIND_OPEN
    reason = str(intent.reason).upper()
    if reason == "STOP" or str(intent.strategy).upper() == "STOP":
        return KIND_STOP
    if reason == "ROLL":
        return KIND_ROLL
    return KIND_EXIT


def round_to_tick(price: float, tick: float | None) -> float:
    """按 `price_tick` 取整（设计 §6.1：报单价格按 `price_tick` 取整）。"""
    if tick is None or not math.isfinite(float(tick)) or float(tick) <= 0.0:
        return float(price)
    value = round(float(price) / float(tick)) * float(tick)
    return float(round(value, 10))


def clamp_price(price: float, lower: float | None, upper: float | None) -> float:
    """夹在涨跌停价之间（设计 §6.1）。"""
    value = float(price)
    if lower is not None and math.isfinite(float(lower)):
        value = max(value, float(lower))
    if upper is not None and math.isfinite(float(upper)):
        value = min(value, float(upper))
    return value


def choose_offset(symbol: str, *, volume_today: float = 0.0, volume_his: float = 0.0) -> str:
    """平仓 offset：SHFE/INE 有今仓用 `CLOSETODAY`，否则 `CLOSE`；其他交易所一律 `CLOSE`（设计 §6.1）。"""
    exchange = str(symbol).partition(".")[0].upper()
    del volume_his  # 只有"仅昨仓"与"其他交易所"两类情形，二者都用 CLOSE
    if exchange in TODAY_FIRST_EXCHANGES and float(volume_today) > 0.0:
        return OFFSET_CLOSE_TODAY
    return OFFSET_CLOSE


def deviation_exceeded(price: float, ref_price: float, atr: float, mult: float) -> bool:
    """开仓放弃：`|现价 − ref_price| > mult × ATR`（设计 §6.1；`abandon_dev_atr` = 0.5）。"""
    if atr is None or not math.isfinite(float(atr)) or float(atr) <= 0.0:
        return False
    if not math.isfinite(float(price)) or not math.isfinite(float(ref_price)):
        return False
    return abs(float(price) - float(ref_price)) > float(mult) * float(atr)



@dataclass(frozen=True)
class QuoteSnapshot:
    """执行所需的行情快照（`quote` 字段口径，规则页 K5：`quote.datetime` 是字符串，不在此使用）。"""

    symbol: str
    last_price: float
    bid_price1: float | None = None
    ask_price1: float | None = None
    upper_limit: float | None = None
    lower_limit: float | None = None
    price_tick: float | None = None
    trading_day: int = 0

    def usable(self) -> bool:
        """对手价与现价是否可用（NaN / 0 / None 视为数据未就绪，设计 §4.5）。"""
        return _valid_price(self.last_price) or _valid_price(self.ask_price1) or _valid_price(self.bid_price1)


def _valid_price(value: float | None) -> bool:
    return value is not None and math.isfinite(float(value)) and float(value) > 0.0


def locked_against(quote: QuoteSnapshot, direction: int) -> bool:
    """方向性封板判定：买入（平空）遇涨停、卖出（平多）遇跌停（设计 §6.1、§4.6）。"""
    if int(direction) > 0:
        return (
            _valid_price(quote.upper_limit)
            and _valid_price(quote.last_price)
            and float(quote.last_price) >= float(quote.upper_limit) - 1e-9
        )
    return (
        _valid_price(quote.lower_limit)
        and _valid_price(quote.last_price)
        and float(quote.last_price) <= float(quote.lower_limit) + 1e-9
    )


@dataclass(frozen=True)
class TradeRecord:
    """成交明细（`order.trade_records` 的简化口径，设计 §6.1）。"""

    price: float
    volume: int
    commission: float = 0.0
    trade_time: int = 0
    trading_day: int = 0


@dataclass(frozen=True)
class OrderSnapshot:
    """柜台订单快照（设计 §6.1 成交判定）。"""

    order_id: str
    status: str
    volume_left: int
    trades: tuple[TradeRecord, ...] = ()
    last_msg: str = ""

    def dead(self) -> bool:
        """订单是否已不在活动状态（可能成交、撤单或拒单）。"""
        return str(self.status).upper() in DEAD_STATUSES

    def filled(self) -> bool:
        """成交判定：`volume_left == 0` 且有成交明细（设计 §6.1）。"""
        return int(self.volume_left) == 0 and bool(self.trades)


class Gateway(Protocol):
    """撮合端接口（`cta.broker.tq.TqBroker` 实现；测试用替身）。"""

    def quote(self, symbol: str) -> QuoteSnapshot | None: ...

    def send_order(
        self,
        *,
        symbol: str,
        direction: int,
        offset: str,
        limit_price: float,
        volume: int,
        order_id: str,
    ) -> str: ...

    def revoke_order(self, *, order_id: str, symbol: str) -> bool: ...

    def order_state(self, order_id: str) -> OrderSnapshot | None: ...


@dataclass
class _Order:
    """在途委托的执行状态（设计 §6.1 状态机）。"""

    intent: OrderIntent
    kind: str
    offset: str
    attempt: int
    order_id: str
    price: float
    status: str
    sent_at: float
    cancel_at: float = 0.0
    fills: list[Fill] = field(default_factory=list)


class Executor:
    """订单执行状态机（设计 §6.1）：报价、超时、追价、放弃、成交判定与 ORDER_RATE 计数。

    `clock` 由调用方注入（回测/测试可控），默认返回 0；`--dry-run` 时只记录事件不报单。
    """

    def __init__(
        self,
        cfg: Config,
        gateway: Gateway,
        *,
        fuse=None,
        alert=None,
        dry_run: bool = False,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._cfg = cfg
        self._gateway = gateway
        self._fuse = fuse
        self._alert = alert
        self.dry_run = bool(dry_run)
        self._clock = clock or (lambda: 0.0)
        self._orders: dict[str, _Order] = {}          # intent_id -> 委托
        self.events: list[dict] = []

    # -- 查询 ---------------------------------------------------------------
    def orders(self) -> list[_Order]:
        return list(self._orders.values())

    def active(self) -> list[_Order]:
        return [order for order in self._orders.values() if order.status in ACTIVE_STATES]

    def status_of(self, intent_id: str) -> str | None:
        order = self._orders.get(str(intent_id))
        return None if order is None else order.status

    def order_id_of(self, intent_id: str) -> str | None:
        order = self._orders.get(str(intent_id))
        return None if order is None else order.order_id

    def has_pending(self, product: str) -> bool:
        return any(
            order.intent.product == product and order.status in ACTIVE_STATES for order in self._orders.values()
        )

    # -- 报单 ---------------------------------------------------------------
    def submit(
        self,
        intent: OrderIntent,
        *,
        atr: float = 0.0,
        volume_today: float = 0.0,
        volume_his: float = 0.0,
    ) -> str | None:
        """登记并报出一笔委托；返回 `order_id`（数据未就绪或放弃时返回 None）。"""
        self._validate(intent)
        kind = classify_intent(intent)
        existing = self._orders.get(str(intent.intent_id))
        if existing is not None:  # 幂等（设计 §6.1）：同一 intent_id 只报一次
            return existing.order_id
        quote = self._gateway.quote(intent.symbol)
        if quote is None or not quote.usable():
            self._record("DATA_NOT_READY", intent, None)
            return None
        if kind == KIND_OPEN and deviation_exceeded(
            self._reference_price(quote), intent.ref_price, atr, self._cfg.settings.execution.abandon_dev_atr
        ):
            self._record("ENTRY_ABANDON", intent, None)
            self._finish(intent, None, ABANDONED, kind)
            self._warn("ENTRY_ABANDON", intent)
            return None
        offset = OFFSET_OPEN if kind == KIND_OPEN else choose_offset(
            intent.symbol, volume_today=volume_today, volume_his=volume_his
        )
        price = self._limit_price(kind, intent, quote, 1)
        if price is None:
            self._record("DATA_NOT_READY", intent, None)
            return None
        order_id = deterministic_order_id(intent.intent_id, 1)
        # 幂等（设计 §6.1）：重启后先按确定性 order_id 查询，已存在则接管，不重复报单
        snapshot = self._gateway.order_state(order_id)
        if snapshot is not None and not snapshot.dead():
            return self._adopt(intent, kind, offset, order_id, price)
        order = _Order(intent, kind, offset, 1, order_id, price, SENT, self._clock())
        self._orders[str(intent.intent_id)] = order
        self._send(order)
        return order_id

    def _adopt(self, intent: OrderIntent, kind: str, offset: str, order_id: str, price: float) -> str:
        """接管重启前已报出的在途委托（设计 §6.1 幂等）。"""
        order = _Order(intent, kind, offset, 1, order_id, price, SENT, self._clock())
        self._orders[str(intent.intent_id)] = order
        self._record("ADOPT", intent, order_id)
        return order_id

    def _send(self, order: _Order) -> None:
        """实际发送报单；`dry-run` 只写日志（设计 §6.6 启动参数）。"""
        if self.dry_run:
            self._record("DRY_RUN_SUBMIT", order.intent, order.order_id, price=order.price, offset=order.offset)
            return
        self._gateway.send_order(
            symbol=order.intent.symbol,
            direction=int(order.intent.direction),
            offset=order.offset,
            limit_price=float(order.price),
            volume=1,
            order_id=order.order_id,
        )
        if order.kind == KIND_OPEN and self._fuse is not None:
            self._fuse.on_order(order.intent.product, action="OPEN")
        self._record(
            "SUBMIT", order.intent, order.order_id, price=order.price, offset=order.offset, attempt=order.attempt
        )


    # -- 推进 ---------------------------------------------------------------
    def on_update(self, now: float | None = None) -> list[Fill]:
        """推进全部在途委托，返回新产生的成交（设计 §6.1）。"""
        stamp = self._clock() if now is None else float(now)
        fills: list[Fill] = []
        for order in list(self.active()):
            snapshot = self._gateway.order_state(order.order_id)
            if order.status == REPRICE:  # 上一次因行情缺失未能重报：下一轮再试
                self._reprice(order, stamp, "RETRY")
                continue
            if snapshot is None and order.status == CANCELING and stamp - order.cancel_at >= self._timeout(order.kind):
                # 柜台始终没有该订单（报单未到达）：按未成交处理，进入追价
                self._reprice(order, stamp, "NOT_FOUND")
                continue
            if snapshot is not None and snapshot.trades:
                fills.extend(self._collect(order, snapshot))
            if snapshot is not None and snapshot.filled():
                order.status = FILLED
                self._record("FILLED", order.intent, order.order_id, price=order.price)
                continue
            if snapshot is not None and snapshot.dead():
                # FINISHED 但 volume_left > 0：撤单/废单/部分成交后撤销 → 未成交（设计 §6.1）
                if snapshot.last_msg and self._fuse is not None and order.kind == KIND_OPEN:
                    self._fuse.on_reject(order.intent.product)
                self._record("NOT_FILLED", order.intent, order.order_id, msg=snapshot.last_msg)
                self._reprice(order, stamp, "NOT_FILLED")
                continue
            if order.status == SENT and stamp - order.sent_at >= self._timeout(order.kind):
                if self._hold_at_limit(order):
                    self._record("LIMIT_HOLD", order.intent, order.order_id)
                    continue
                self._cancel(order, stamp)
                continue
            if order.status == CANCELING and stamp - order.cancel_at >= self._timeout(order.kind):
                # 撤单未确认不等于已撤单（规则页 K8）：继续等待，再次发撤单请求
                self._gateway.revoke_order(order_id=order.order_id, symbol=order.intent.symbol)
        return fills

    def _collect(self, order: _Order, snapshot: OrderSnapshot) -> list[Fill]:
        """把柜台成交明细转成 `Fill`，同一明细只记一次。"""
        new: list[Fill] = []
        done = len(order.fills)
        for trade in snapshot.trades[done:]:
            fill = Fill(
                order_id=order.order_id,
                intent_id=str(order.intent.intent_id),
                symbol=str(order.intent.symbol),
                direction=int(order.intent.direction),
                offset=str(order.offset),
                price=float(trade.price),
                volume=int(trade.volume),
                commission=float(trade.commission),
                trade_time=int(trade.trade_time),
                trading_day=int(trade.trading_day),
            )
            order.fills.append(fill)
            new.append(fill)
        return new

    def _cancel(self, order: _Order, now: float) -> None:
        """超时撤单：撤单确认前不重报（设计 §6.1、规则页 K8）。"""
        if self.dry_run:
            order.status = CANCELING
            order.cancel_at = now
            self._record("DRY_RUN_CANCEL", order.intent, order.order_id)
            return
        if self._gateway.revoke_order(order_id=order.order_id, symbol=order.intent.symbol):
            if order.kind == KIND_OPEN and self._fuse is not None:
                self._fuse.on_cancel(order.intent.product, action="OPEN")
        order.status = CANCELING
        order.cancel_at = now
        self._record("CANCEL", order.intent, order.order_id, attempt=order.attempt)

    def _reprice(self, order: _Order, now: float, reason: str) -> None:
        """追价或放弃（设计 §6.1 状态图 REPRICE / ABANDONED）。"""
        policy = self._cfg.settings.execution
        if order.kind == KIND_OPEN and order.attempt > int(policy.open_max_reprice):
            self._finish(order.intent, order, ABANDONED, order.kind, reason=reason)
            self._warn("ENTRY_ABANDON", order.intent, detail=reason)
            return
        quote = self._gateway.quote(order.intent.symbol)
        if quote is None or not quote.usable():
            order.status = REPRICE
            return
        attempt = order.attempt + 1
        price = self._limit_price(order.kind, order.intent, quote, attempt)
        if price is None:
            order.status = REPRICE
            return
        order.attempt = attempt
        order.order_id = deterministic_order_id(order.intent.intent_id, attempt)
        order.price = float(price)
        order.status = SENT
        order.sent_at = now
        self._send(order)

    def _finish(self, intent: OrderIntent, order: _Order | None, status: str, kind: str, *, reason: str = "") -> None:
        """把委托置为终态并记录事件。"""
        if order is not None:
            order.status = status
            order_id = order.order_id
        else:
            order_id = ""
            self._orders[str(intent.intent_id)] = _Order(
                intent,
                kind,
                OFFSET_OPEN if kind == KIND_OPEN else OFFSET_CLOSE,
                0,
                "",
                0.0,
                status,
                self._clock(),
            )
        self._record(status, intent, order_id, reason=reason)


    # -- 报价 ---------------------------------------------------------------
    def _limit_price(self, kind: str, intent: OrderIntent, quote: QuoteSnapshot, attempt: int) -> float | None:
        """按类别给出报单价（设计 §6.1 报价表）：对手价 + 顺价跳数，按 tick 取整并夹板。"""
        side = self._order_side(intent)
        base = self._opponent_price(side, quote)
        if base is None:
            return None
        policy = self._cfg.settings.execution
        tick = float(quote.price_tick) if quote.price_tick else 0.0
        if kind == KIND_OPEN:
            extra = max(int(attempt) - 1, 0) * int(policy.reprice_step_ticks)
        elif kind == KIND_STOP:
            extra = int(policy.stop_extra_ticks)
        else:  # EXIT / ROLL：每次 +1 跳，上限 exit_max_extra_ticks
            extra = min(max(int(attempt) - 1, 0), int(policy.exit_max_extra_ticks)) * int(policy.reprice_step_ticks)
        price = float(base) + int(side) * float(extra) * tick
        price = round_to_tick(price, quote.price_tick)
        return clamp_price(price, quote.lower_limit, quote.upper_limit)

    @staticmethod
    def _order_side(intent: OrderIntent) -> int:
        """报单方向：开仓与持仓方向一致，平仓与持仓方向相反（设计 §6.1）。"""
        return int(intent.direction) if str(intent.action).upper() == "OPEN" else -int(intent.direction)

    @staticmethod
    def _opponent_price(direction: int, quote: QuoteSnapshot) -> float | None:
        """对手价：买入取卖一、卖出取买一；缺失时退化为现价（设计 §6.1）。"""
        if int(direction) > 0:
            if _valid_price(quote.ask_price1):
                return float(quote.ask_price1)
        elif _valid_price(quote.bid_price1):
            return float(quote.bid_price1)
        if _valid_price(quote.last_price):
            return float(quote.last_price)
        if _valid_price(quote.ask_price1):
            return float(quote.ask_price1)
        if _valid_price(quote.bid_price1):
            return float(quote.bid_price1)
        return None

    @staticmethod
    def _reference_price(quote: QuoteSnapshot) -> float:
        """偏离判定用的现价：优先最新价，其次对手价。"""
        if _valid_price(quote.last_price):
            return float(quote.last_price)
        other = Executor._opponent_price(1, quote)
        return float(other) if other is not None else math.nan

    def _timeout(self, kind: str) -> float:
        policy = self._cfg.settings.execution
        if kind == KIND_OPEN:
            return float(policy.open_timeout_s)
        if kind == KIND_STOP:
            return float(policy.stop_timeout_s)
        return float(policy.exit_timeout_s)

    def _hold_at_limit(self, order: _Order) -> bool:
        """涨跌停封板：止损与平仓保持排队、不撤单（设计 §6.1）。"""
        if order.kind == KIND_OPEN:
            return False
        quote = self._gateway.quote(order.intent.symbol)
        if quote is None:
            return False
        return locked_against(quote, self._order_side(order.intent))

    # -- 校验与记录 ---------------------------------------------------------
    @staticmethod
    def _validate(intent: OrderIntent) -> None:
        """报单前断言：具体合约、方向合法（设计 §6.1、规则页 K6、C2）。"""
        symbol = str(intent.symbol)
        assert symbol and not symbol.startswith("KQ."), f"禁止对主连/指数报单：{symbol!r}"
        assert int(intent.direction) in (1, -1), f"方向非法：{intent.direction}"

    def _record(self, event: str, intent: OrderIntent, order_id: str | None, **extra) -> None:
        entry = {"event": event, "intent_id": str(intent.intent_id), "order_id": order_id, "product": str(intent.product)}
        entry.update(extra)
        self.events.append(entry)

    def _warn(self, event: str, intent: OrderIntent, *, detail: str = "") -> None:
        if self._alert is not None:
            text = f"{intent.product} {intent.strategy} {event}"
            if detail:
                text = f"{text} ({detail})"
            self._alert.send("WARN", event, text, product=str(intent.product))


# ---------------------------------------------------------------------------
# 换月两腿（设计 §6.2）
# ---------------------------------------------------------------------------
OLD_LEG = "CLOSE_OLD"
NEW_LEG = "OPEN_NEW"
ROLL_DONE = "DONE"
ROLL_ABORTED = "ABORT"


def open_phases() -> tuple[str, ...]:
    """可换月的持仓阶段（设计 §4.6、§6.2：ROLLING 之外的活动阶段）。"""
    from cta.stops import OPEN_PHASES

    return tuple(OPEN_PHASES)


@dataclass
class RollLeg:
    """一次换月的执行进度（设计 §6.2 执行与止损迁移）。"""

    plan: RollPlan
    position: PositionState
    gap: float
    old_intent_id: str
    new_intent_id: str = ""
    old_fill: Fill | None = None
    new_fill: Fill | None = None
    stage: str = OLD_LEG
    abort_reason: str = ""



class RollExecutor:
    """换月两腿执行（设计 §6.2）：先平旧合约、后开新合约，止损整体平移。

    `risk_check(plan, position)` 在开新腿前做风控复核（保证金与风险金额），返回非空字符串表示复核失败
    （只平不开，`ROLL_ABORT`）。换月判定本身由 `cta.data.roll.roll_plan` 生成，回测与实盘共用。
    旧腿报单起到新腿成交止，持仓阶段为 `ROLLING`（由 `cta.stops.StopManager.start_roll` 设置）。
    """

    def __init__(
        self,
        executor: Executor,
        stops,
        *,
        risk_check: Callable[[RollPlan, PositionState], str | None] | None = None,
        alert=None,
    ) -> None:
        self._executor = executor
        self._stops = stops
        self._risk_check = risk_check
        self._alert = alert
        self.legs: dict[str, RollLeg] = {}

    # -- 启动 ---------------------------------------------------------------
    def begin(
        self,
        plan: RollPlan,
        *,
        ref_price: float,
        atr: float = 0.0,
        gap: float = 0.0,
        volume_today: float = 0.0,
        volume_his: float = 0.0,
    ) -> str | None:
        """进入 ROLLING 并报出旧腿平仓（设计 §6.2「执行」）。"""
        position = self._stops.positions.get(plan.product)
        if position is None or position.phase not in open_phases():
            return None
        if plan.product in self.legs and self.legs[plan.product].stage in (OLD_LEG, NEW_LEG):
            return self.legs[plan.product].old_intent_id
        self._stops.start_roll(plan)
        intent = OrderIntent(
            intent_id=f"ROLL:{plan.product}:{plan.decided_day}:old",
            product=plan.product,
            symbol=str(plan.old),
            action="CLOSE",
            direction=int(position.direction),
            ref_price=float(ref_price),
            stop_dist=0.0,
            strategy=str(position.strategy),
            scale=str(position.scale),
            risk_period=str(position.risk_period),
            risk_atr=float(position.entry_atr),
            ladder_step=None,
            reason="ROLL",
        )
        self.legs[plan.product] = RollLeg(plan=plan, position=position, gap=float(gap), old_intent_id=intent.intent_id)
        self._executor.submit(intent, atr=atr, volume_today=volume_today, volume_his=volume_his)
        return intent.intent_id

    # -- 推进 ---------------------------------------------------------------
    def on_fill(self, fill: Fill) -> RollLeg | None:
        """处理换月相关的成交（旧腿 → 风控复核 → 新腿 → 止损平移）。"""
        for leg in self.legs.values():
            if str(fill.intent_id) == leg.old_intent_id and leg.stage == OLD_LEG:
                leg.old_fill = fill
                return self._open_new_leg(leg)
            if str(fill.intent_id) == leg.new_intent_id and leg.stage == NEW_LEG:
                leg.new_fill = fill
                leg.stage = ROLL_DONE
                self._stops.on_roll_filled(leg.plan.product, leg.old_fill, fill)
                return leg
        return None

    def on_fills(self, fills) -> list[RollLeg]:
        """批量处理一次 `Executor.on_update` 的成交。"""
        out: list[RollLeg] = []
        for fill in fills:
            leg = self.on_fill(fill)
            if leg is not None:
                out.append(leg)
        return out

    def on_abandon(self, intent_id: str) -> RollLeg | None:
        """新腿放弃 → 只平不开，进入 `ROLL_ABORT`（设计 §6.2、§4.6 状态图）。"""
        for leg in self.legs.values():
            if leg.stage == NEW_LEG and str(intent_id) == leg.new_intent_id:
                return self._abort(leg, "ROLL_ABORT")
        return None

    def on_abandons(self, intent_ids) -> list[RollLeg]:
        out: list[RollLeg] = []
        for intent_id in intent_ids:
            leg = self.on_abandon(intent_id)
            if leg is not None:
                out.append(leg)
        return out

    def _open_new_leg(self, leg: RollLeg) -> RollLeg:
        position = self._stops.positions.get(leg.plan.product)
        if position is None:
            leg.stage = ROLL_ABORTED
            leg.abort_reason = "POSITION_MISSING"
            return leg
        reason = None if self._risk_check is None else self._risk_check(leg.plan, position)
        if reason:  # 风控复核失败 → 只平不开（设计 §6.2「风控复核」行）
            return self._abort(leg, str(reason))
        ref_price = shift_price_across_roll(float(leg.old_fill.price), float(leg.gap))
        intent = OrderIntent(
            intent_id=f"ROLL:{leg.plan.product}:{leg.plan.decided_day}:new",
            product=leg.plan.product,
            symbol=str(leg.plan.new),
            action="OPEN",
            direction=int(position.direction),
            ref_price=float(ref_price),
            stop_dist=float(position.r_price),
            strategy=str(position.strategy),
            scale=str(position.scale),
            risk_period=str(position.risk_period),
            risk_atr=float(position.entry_atr),
            ladder_step=position.ladder_step,
            reason="ROLL",
        )
        leg.new_intent_id = intent.intent_id
        leg.stage = NEW_LEG
        self._executor.submit(intent, atr=float(position.entry_atr))
        return leg

    def _abort(self, leg: RollLeg, reason: str) -> RollLeg:
        leg.stage = ROLL_ABORTED
        leg.abort_reason = str(reason)
        self._stops.abort_roll(leg.plan.product)
        if self._alert is not None:
            self._alert.send("WARN", "ROLL_ABORT", f"{leg.plan.product} 换月只平不开：{reason}")
        return leg

