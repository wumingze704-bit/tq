"""回测撮合（SimBroker）：按下一根 1H 开盘价成交，含滑点、放弃、封板与换月两腿。

设计 §7.1 回测引擎撮合规则「成交」「换月」，成本口径见 §7.2（`backtest.costs`）。
全部价格为所交易具体合约的真实价格（设计 §3.5 第 7 条）；本模块纯逻辑，不导入 tqsdk。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from backtest.costs import CostModel
from cta.broker.base import Broker, ContractSpec
from cta.config import Config
from cta.models import Bar, Fill, OrderIntent
from cta.universe import is_limit_locked

#: 放弃原因（写入影子账本与统计，设计 §7.1「成交」）。
ENTRY_ABANDON = "ENTRY_ABANDON"
#: 封板导致本根不成交（开仓放弃、止损/平仓顺延，设计 §7.1「成交」）。
LIMIT_BLOCKED = "LIMIT_BLOCKED"
#: 换月新腿放弃（只平不开，设计 §7.1「换月」）。
ROLL_ABORT = "ROLL_ABORT"

#: 同一根开盘的成交顺序：先平仓，后开仓。
ACTION_ORDER = {"CLOSE": 0, "OPEN": 1}


def limit_prices(prev_close: float | None, limit_pct: float | None) -> tuple[float | None, float | None]:
    """涨跌停价 = 该合约前一交易日真实收盘价 × (1 ± `limit_pct`)（设计 §7.1「成交」）。"""
    if prev_close is None or limit_pct is None:
        return None, None
    close, pct = float(prev_close), float(limit_pct)
    if not math.isfinite(close) or not math.isfinite(pct):
        return None, None
    return close * (1.0 + pct), close * (1.0 - pct)


def entry_fill_price(open_price: float, direction: int, slip_ticks: float, tick: float) -> float:
    """开仓成交价 = `O + dir × slip_ticks × tick`（设计 §7.1）。"""
    return float(open_price) + int(direction) * float(slip_ticks) * float(tick)


def exit_fill_price(open_price: float, direction: int, slip_ticks: float, tick: float) -> float:
    """策略平仓 / 时间止损成交价 = `O − dir × slip_ticks × tick`（设计 §7.1）。"""
    return float(open_price) - int(direction) * float(slip_ticks) * float(tick)


def stop_fill_price(open_price: float, stop: float, direction: int, slip_ticks: float, tick: float) -> float:
    """止损成交价：多头 `min(stop, O) − slip`，空头 `max(stop, O) + slip`（设计 §7.1）。"""
    if int(direction) > 0:
        return min(float(stop), float(open_price)) - float(slip_ticks) * float(tick)
    return max(float(stop), float(open_price)) + float(slip_ticks) * float(tick)


def is_entry_abandoned(open_price: float, ref_price: float, atr: float, mult: float) -> bool:
    """开仓放弃：`|O − ref_price| > mult × ATR`（设计 §7.1，`abandon_dev_atr` = 0.5）。"""
    if atr is None or not math.isfinite(float(atr)) or float(atr) <= 0.0:
        return False
    return abs(float(open_price) - float(ref_price)) > float(mult) * float(atr)


def locked_against_entry(
    bar: Bar,
    direction: int,
    limits: tuple[float | None, float | None],
    tick: float,
    tol_ticks: float = 2.0,
) -> bool:
    """封板方向与开仓方向相反（涨停买、跌停卖）→ 开仓放弃（设计 §7.1）。"""
    up, down = limits
    if not is_limit_locked(bar.high, bar.low, tick, up, down, tol_ticks=float(tol_ticks)):
        return False
    if int(direction) > 0:
        return up is None or abs(float(bar.high) - float(up)) <= tick + 1e-9
    return down is None or abs(float(bar.low) - float(down)) <= tick + 1e-9


def is_open_at_limit(
    open_price: float,
    direction: int,
    limits: tuple[float | None, float | None],
    tick: float,
    tol_ticks: float,
) -> bool:
    """开盘贴板：开仓方向上 `O` 距涨跌停价 ≤ `open_limit_abandon_ticks` 跳 → 放弃（设计 §7.1）。"""
    up, down = limits
    limit = up if int(direction) > 0 else down
    if limit is None or not math.isfinite(float(limit)):
        return False
    return abs(float(open_price) - float(limit)) <= float(tol_ticks) * float(tick) + 1e-9


@dataclass
class _Pending:
    """排队中的委托意图（下一次开盘撮合）。"""

    intent: OrderIntent
    spec: ContractSpec
    atr: float
    seq: int


class SimBroker(Broker):
    """本地 1H 撮合（设计 §7.1）：禁止同根成交、时段首根额外滑点、封板顺延与换月两腿。"""

    def __init__(self, cfg: Config, costs: CostModel, specs: dict[str, ContractSpec] | None = None) -> None:
        self._cfg = cfg
        self._costs = costs
        self._specs: dict[str, ContractSpec] = dict(specs or {})
        self._pending: dict[str, _Pending] = {}
        self._entry_day: dict[str, int] = {}
        self._seq = 0
        self.abandons: list[dict] = []
        self.blocked: list[dict] = []
        self.rejects: list[dict] = []

    # -- 规格与队列 -----------------------------------------------------------
    def spec_for(self, symbol: str) -> ContractSpec:
        try:
            return self._specs[str(symbol)]
        except KeyError as exc:
            raise KeyError(f"缺少合约 {symbol!r} 的价格跳与乘数") from exc

    def register_spec(self, spec: ContractSpec) -> ContractSpec:
        self._specs[spec.symbol] = spec
        return spec

    def submit(self, intent: OrderIntent, *, atr: float = 0.0) -> str:
        """登记意图；同一 `intent_id` 重复提交视为同一笔（幂等，设计 §6.1）。"""
        if str(intent.intent_id) in self._pending:
            return str(intent.intent_id)
        self._seq += 1
        self._pending[str(intent.intent_id)] = _Pending(intent, self.spec_for(intent.symbol), float(atr), self._seq)
        return str(intent.intent_id)

    def pending_intents(self) -> list[OrderIntent]:
        return [item.intent for item in self._ordered()]

    def cancel(self, intent_id: str) -> bool:
        return self._pending.pop(str(intent_id), None) is not None

    def has_pending(self, product: str) -> bool:
        return any(item.intent.product == product for item in self._pending.values())

    def _ordered(self) -> list[_Pending]:
        return sorted(
            self._pending.values(),
            key=lambda item: (ACTION_ORDER.get(item.intent.action, 9), item.seq),
        )

    # -- 开盘撮合 -------------------------------------------------------------
    def on_open(
        self,
        bars: dict[str, Bar],
        *,
        session_open: bool = False,
        limits: dict[str, tuple[float | None, float | None]] | None = None,
        dt: int = 0,
    ) -> list[Fill]:
        """在下一根 1H 开盘撮合全部排队意图（先平仓后开仓，设计 §7.1）。

        `bars` 以具体合约为键（真实价格）；某合约本根无 K 线时该意图继续排队，下一根重判。
        """
        limits = limits or {}
        fills: list[Fill] = []
        for item in self._ordered():
            bar = bars.get(item.intent.symbol)
            if bar is None:
                continue
            limit = limits.get(item.intent.symbol, (None, None))
            if item.intent.action == "OPEN":
                fill = self._open_fill(item, bar, session_open, limit, dt)
            else:
                fill = self._close_fill(item, bar, limit, dt)
            if fill is not None:
                self._pending.pop(item.intent.intent_id, None)
                fills.append(fill)
        return fills

    def _open_fill(
        self,
        item: _Pending,
        bar: Bar,
        session_open: bool,
        limits: tuple[float | None, float | None],
        dt: int,
    ) -> Fill | None:
        intent, spec = item.intent, item.spec
        tol = float(self._cfg.universe.rules.limit_lock_tol_ticks)
        if locked_against_entry(bar, intent.direction, limits, spec.price_tick, tol):
            self.rejects.append({"intent_id": intent.intent_id, "reason": LIMIT_BLOCKED, "action": "OPEN"})
            self.abandons.append({"intent_id": intent.intent_id, "reason": LIMIT_BLOCKED})
            return None
        if is_open_at_limit(
            bar.open,
            intent.direction,
            limits,
            spec.price_tick,
            float(self._cfg.universe.rules.open_limit_abandon_ticks),
        ):
            # 设计 §7.1：开仓方向开盘价贴板（≤ 1 跳）→ 对手盘通常为空，放弃
            self.rejects.append({"intent_id": intent.intent_id, "reason": ENTRY_ABANDON, "action": "OPEN"})
            self.abandons.append({"intent_id": intent.intent_id, "reason": ENTRY_ABANDON})
            return None
        mult = float(self._cfg.settings.execution.abandon_dev_atr)
        if is_entry_abandoned(bar.open, intent.ref_price, item.atr, mult):
            self.rejects.append({"intent_id": intent.intent_id, "reason": ENTRY_ABANDON, "action": "OPEN"})
            self.abandons.append({"intent_id": intent.intent_id, "reason": ENTRY_ABANDON})
            return None
        slip = self._costs.slip_ticks("entry", session_open=session_open, ticks=spec.price_tick)
        price = entry_fill_price(bar.open, intent.direction, slip, spec.price_tick)
        commission = self._commission(intent, price, "OPEN", bar.trading_day)
        self._entry_day[intent.product] = int(bar.trading_day)
        return self._fill(intent, bar, price, "OPEN", commission, dt)

    def _close_fill(
        self,
        item: _Pending,
        bar: Bar,
        limits: tuple[float | None, float | None],
        dt: int,
    ) -> Fill | None:
        intent, spec = item.intent, item.spec
        if is_limit_locked(
            bar.high,
            bar.low,
            spec.price_tick,
            limits[0],
            limits[1],
            tol_ticks=float(self._cfg.universe.rules.limit_lock_tol_ticks),
        ):
            # 止损或平仓被封板：本根不成交，顺延到下一根重判（设计 §7.1）
            self.blocked.append({"intent_id": intent.intent_id, "reason": LIMIT_BLOCKED, "product": intent.product})
            return None
        slip = self._costs.slip_ticks("exit", ticks=spec.price_tick)
        price = exit_fill_price(bar.open, intent.direction, slip, spec.price_tick)
        return self._close_at(intent, spec, bar, price, dt)

    def stop_fill(
        self,
        bar: Bar,
        *,
        product: str,
        symbol: str,
        direction: int,
        stop: float,
        limits: tuple[float | None, float | None] = (None, None),
    ) -> Fill | None:
        """止损成交（设计 §7.1）：开盘已越过止损按开盘价；封板则本根不成交并由调用方统计。"""
        spec = self.spec_for(symbol)
        if is_limit_locked(
            bar.high,
            bar.low,
            spec.price_tick,
            limits[0],
            limits[1],
            tol_ticks=float(self._cfg.universe.rules.limit_lock_tol_ticks),
        ):
            self.blocked.append({"intent_id": f"STOP:{product}", "reason": LIMIT_BLOCKED, "product": product})
            return None
        slip = self._costs.slip_ticks("stop", ticks=spec.price_tick)
        price = stop_fill_price(bar.open, stop, direction, slip, spec.price_tick)
        intent = OrderIntent(
            intent_id=f"STOP:{product}:{bar.datetime}",
            product=product,
            symbol=symbol,
            action="CLOSE",
            direction=int(direction),
            ref_price=float(stop),
            stop_dist=0.0,
            strategy="STOP",
            scale="",
            risk_period="1h",
            risk_atr=0.0,
            ladder_step=None,
            reason="STOP",
        )
        return self._close_at(intent, spec, bar, price, bar.datetime)

    def close_at_close(self, bar: Bar, *, product: str, symbol: str, direction: int, reason: str) -> Fill:
        """节前处理：以该交易日最后一根收盘价 ∓ `slip_exit_ticks` 成交（设计 §4.6、§7.1）。"""
        spec = self.spec_for(symbol)
        slip = self._costs.slip_ticks("exit", ticks=spec.price_tick)
        price = exit_fill_price(bar.close, direction, slip, spec.price_tick)
        intent = OrderIntent(
            intent_id=f"{reason}:{product}:{bar.datetime}",
            product=product,
            symbol=symbol,
            action="CLOSE",
            direction=int(direction),
            ref_price=float(bar.close),
            stop_dist=0.0,
            strategy=reason,
            scale="",
            risk_period="1h",
            risk_atr=0.0,
            ladder_step=None,
            reason=reason,
        )
        return self._close_at(intent, spec, bar, price, bar.datetime)

    # -- 内部工具 -------------------------------------------------------------
    def _close_at(self, intent: OrderIntent, spec: ContractSpec, bar: Bar, price: float, dt: int) -> Fill:
        entry_day = self._entry_day.get(intent.product)
        offset = "CLOSE" if entry_day is None or int(entry_day) != int(bar.trading_day) else "CLOSETODAY"
        commission = self._commission(intent, price, offset, bar.trading_day)
        self._entry_day.pop(intent.product, None)
        return self._fill(intent, bar, price, offset, commission, int(dt or bar.datetime))

    def _commission(self, intent: OrderIntent, price: float, offset: str, trading_day: int) -> float:
        spec = self.spec_for(intent.symbol)
        entry_day = self._entry_day.get(intent.product)
        is_today = entry_day is not None and int(entry_day) == int(trading_day)
        breakdown = self._costs.commission(
            intent.product, price, spec.multiplier, offset, symbol=intent.symbol, is_close_today=is_today
        )
        return float(breakdown.commission)

    def _fill(self, intent: OrderIntent, bar: Bar, price: float, offset: str, commission: float, dt: int) -> Fill:
        return Fill(
            order_id=f"{intent.intent_id}-{int(bar.datetime)}",
            intent_id=str(intent.intent_id),
            symbol=str(intent.symbol),
            direction=int(intent.direction),
            offset=str(offset),
            price=float(price),
            volume=1,
            commission=float(commission),
            trade_time=int(dt or bar.datetime),
            trading_day=int(bar.trading_day),
        )



