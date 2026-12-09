"""持仓止损状态机：初始止损、保本、吊灯、时间止损、节前处理与止损单调约束。

设计 §4.6 持仓止损状态机；换月价格平移见设计 §6.2。全部为纯逻辑：价格以快照注入，
不依赖 tqsdk 对象，也不导入 tqsdk。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Mapping

from cta.clock import from_ns
from cta.config import Config, StopsCfg
from cta.models import Bar, Fill, OrderIntent, PositionState, RollPlan

PENDING_ENTRY = "PENDING_ENTRY"
INITIAL = "INITIAL"
BREAKEVEN = "BREAKEVEN"
TRAILING = "TRAILING"
ROLLING = "ROLLING"
PENDING_EXIT = "PENDING_EXIT"
CLOSED = "CLOSED"

PHASES = (PENDING_ENTRY, INITIAL, BREAKEVEN, TRAILING, ROLLING, PENDING_EXIT, CLOSED)
OPEN_PHASES = (INITIAL, BREAKEVEN, TRAILING)

EXIT_STOP = "STOP"
EXIT_BREAKEVEN = "BREAKEVEN"
EXIT_TRAIL = "TRAIL"
EXIT_TIME = "TIME"
EXIT_STRATEGY = "STRATEGY"
EXIT_HOLIDAY = "HOLIDAY"
EXIT_GUARD = "GUARD"
EXIT_ROLL_ABORT = "ROLL_ABORT"


def ceil_tick(price: float, tick: float) -> float:
    """向上取整到最小变动价位。"""
    if tick <= 0:
        return float(price)
    return round(math.ceil(round(price / tick, 9)) * tick, 10)


def floor_tick(price: float, tick: float) -> float:
    """向下取整到最小变动价位。"""
    if tick <= 0:
        return float(price)
    return round(math.floor(round(price / tick, 9)) * tick, 10)


def natural_day_gap(start_day: int, end_day: int) -> int:
    """两个 YYYYMMDD 之间的自然日差。"""
    start = datetime.strptime(str(start_day), "%Y%m%d").date()
    end = datetime.strptime(str(end_day), "%Y%m%d").date()
    return (end - start).days


def clip_stop_distance(
    ref_price: float, stop_raw: float | None, atr: float, price_tick: float, cfg: StopsCfg
) -> float:
    """止损距离约束（设计 §4.6 止损距离）：clip 到 [min×ATR, max×ATR] 并向上取整到跳。"""
    if stop_raw is None:
        distance = cfg.initial_atr_mult * float(atr)
    else:
        distance = abs(float(ref_price) - float(stop_raw))
    lower = cfg.min_initial_atr_mult * float(atr)
    upper = cfg.initial_atr_mult * float(atr)
    distance = min(max(distance, lower), upper)
    return ceil_tick(distance, float(price_tick))


def stop_price_for(ref_price: float, stop_dist: float, direction: int) -> float:
    """由方向与距离给出止损价：多头在下方，空头在上方。"""
    return float(ref_price) - int(direction) * float(stop_dist)


@dataclass(frozen=True)
class PriceSnapshot:
    """实时价格快照（设计 §4.6 触发机制），`*_price1` 为 None/NaN/0 视为无效。"""

    product: str
    last_price: float
    bid_price1: float | None = None
    ask_price1: float | None = None
    upper_limit: float | None = None
    lower_limit: float | None = None


@dataclass(frozen=True)
class ContractMeta:
    """持仓合约的静态口径：最小变动价位、乘数、往返手续费（元/手）。"""

    price_tick: float
    multiplier: float
    roundtrip_fee: float


class StopManager:
    """持仓止损状态机（设计 §4.6）：开仓写初始止损，1H 结算更新保本/吊灯，实时价触发离场。"""

    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg
        self.positions: dict[str, PositionState] = {}
        self._meta: dict[str, ContractMeta] = {}
        self._confirm: dict[str, int] = {}
        self._cooldown: dict[tuple[str, str], int] = {}
        self._atr_now: dict[str, float] = {}

    # -- 账目口径 -----------------------------------------------------------
    def r_money(self, stop_dist: float, meta: ContractMeta) -> float:
        """1R 金额 = (R + slip_stop_ticks × tick) × multiplier + roundtrip_fee（设计 §4.6）。"""
        slip = float(self._cfg.costs.default.slip_stop_ticks)
        return (float(stop_dist) + slip * meta.price_tick) * meta.multiplier + meta.roundtrip_fee

    def breakeven_price(self, pos: PositionState, meta: ContractMeta) -> float:
        """保本价（设计 §4.6）：多头 ceil_tick(entry + fee/mult + 1 跳)，空头对称。"""
        offset = meta.roundtrip_fee / meta.multiplier + meta.price_tick
        if pos.direction > 0:
            return ceil_tick(pos.entry_price + offset, meta.price_tick)
        return floor_tick(pos.entry_price - offset, meta.price_tick)

    def chandelier_price(self, pos: PositionState, atr_now: float, meta: ContractMeta) -> float:
        """吊灯线：`chandelier_atr_mult × max(ATR_r_now, floor × ATR_r_entry)`（设计 §4.6）。"""
        stops = self._cfg.settings.stops
        atr = max(float(atr_now), float(stops.chandelier_atr_floor) * float(pos.entry_atr))
        distance = float(stops.chandelier_atr_mult) * atr
        if pos.direction > 0:
            return floor_tick(pos.mfe_price - distance, meta.price_tick)
        return ceil_tick(pos.mfe_price + distance, meta.price_tick)

    def ladder_price(self, pos: PositionState, meta: ContractMeta) -> float | None:
        """阶梯止损（设计 §4.6）：仅 `ladder_step` 非空且已进入 BREAKEVEN 后生效，`k ≥ 2` 才算。"""
        step = pos.ladder_step
        if step is None or float(step) <= 0 or pos.phase not in (BREAKEVEN, TRAILING):
            return None
        move = (float(pos.mfe_price) - float(pos.entry_price)) * int(pos.direction)
        k = int(math.floor(move / float(step) + 1e-9))
        if k < 2:
            return None
        raw = float(pos.entry_price) + int(pos.direction) * (k - 1) * float(step)
        if pos.direction > 0:
            return floor_tick(raw, meta.price_tick)
        return ceil_tick(raw, meta.price_tick)

    def mfe_r(self, pos: PositionState) -> float:
        """当前 MFE 折算的 R 倍数。"""
        if pos.r_price <= 0:
            return 0.0
        if pos.direction > 0:
            return (pos.mfe_price - pos.entry_price) / pos.r_price
        return (pos.entry_price - pos.mfe_price) / pos.r_price

    # -- 开仓 ---------------------------------------------------------------
    def new_pending(self, intent: OrderIntent, *, atr: float) -> PositionState:
        """开仓意图通过校验 → PENDING_ENTRY（设计 §4.6 状态图起点）。"""
        stop_dist = float(intent.stop_dist)
        stop = stop_price_for(intent.ref_price, stop_dist, intent.direction)
        pos = PositionState(
            product=intent.product,
            symbol=intent.symbol,
            strategy=intent.strategy or str(intent.intent_id).split(":", 1)[0],
            scale=intent.scale,
            direction=int(intent.direction),
            volume=1,
            entry_price=float(intent.ref_price),
            entry_time=0,
            entry_trading_day=0,
            entry_atr=float(atr),
            initial_stop=stop,
            stop=stop,
            risk_period=intent.risk_period,
            ladder_step=intent.ladder_step,
            ladder_stop=None,
            r_price=stop_dist,
            r_money=0.0,
            mfe_price=float(intent.ref_price),
            mae_price=float(intent.ref_price),
            bars_held=0,
            phase=PENDING_ENTRY,
            phase_before_roll="",
            signal_id=str(intent.intent_id),
        )
        self.positions[pos.product] = pos
        return pos

    def on_fill(
        self,
        intent: OrderIntent,
        fill: Fill,
        *,
        atr_entry: float,
        meta: ContractMeta,
        trading_day: int = 0,
        strategy: str = "",
    ) -> PositionState:
        """成交定止损（设计 §4.6）：initial_stop = fill − dir × stop_dist；R = stop_dist。"""
        stop_dist = float(intent.stop_dist) if intent.stop_dist else float(fill.price) * 0.0
        entry = float(fill.price)
        stop = stop_price_for(entry, stop_dist, int(intent.direction))
        pos = PositionState(
            product=intent.product,
            symbol=str(fill.symbol),
            strategy=strategy or intent.strategy or str(intent.intent_id).split(":", 1)[0],
            scale=intent.scale,
            direction=int(intent.direction),
            volume=1,
            entry_price=entry,
            entry_time=int(fill.trade_time),
            entry_trading_day=int(fill.trading_day or trading_day),
            entry_atr=float(atr_entry),
            initial_stop=stop,
            stop=stop,
            risk_period=intent.risk_period,
            ladder_step=intent.ladder_step,
            ladder_stop=None,
            r_price=stop_dist,
            r_money=self.r_money(stop_dist, meta),
            mfe_price=entry,
            mae_price=entry,
            bars_held=0,
            phase=INITIAL,
            phase_before_roll="",
            signal_id=str(intent.intent_id),
            order_ids=[str(fill.order_id)],
        )
        self.positions[pos.product] = pos
        self._meta[pos.product] = meta
        self._atr_now[pos.product] = float(atr_entry)
        self._confirm.pop(pos.product, None)
        return pos

    # -- 影子账本（设计 §4.7：与真实成交同一 §4.6 管理） ----------------------
    def on_shadow_fill(
        self,
        *,
        product: str,
        symbol: str,
        strategy: str,
        direction: int,
        entry_price: float,
        stop_dist: float,
        atr_entry: float,
        meta: ContractMeta,
        trading_day: int = 0,
        entry_time: int = 0,
        scale: str = "normal",
        risk_period: str = "1h",
        ladder_step: float | None = None,
    ) -> PositionState:
        """影子仓位成交定止损（设计 §4.7）：与 `on_fill` 同一 `PositionState`，止损按 §4.6 管理。"""
        entry = float(entry_price)
        distance = float(stop_dist)
        stop = stop_price_for(entry, distance, int(direction))
        pos = PositionState(
            product=str(product),
            symbol=str(symbol),
            strategy=str(strategy),
            scale=str(scale),
            direction=int(direction),
            volume=1,
            entry_price=entry,
            entry_time=int(entry_time),
            entry_trading_day=int(trading_day),
            entry_atr=float(atr_entry),
            initial_stop=stop,
            stop=stop,
            risk_period=str(risk_period),
            ladder_step=ladder_step,
            ladder_stop=None,
            r_price=distance,
            r_money=self.r_money(distance, meta),
            mfe_price=entry,
            mae_price=entry,
            bars_held=0,
            phase=INITIAL,
            phase_before_roll="",
            signal_id=f"shadow:{strategy}:{product}:{int(entry_time)}",
        )
        self.positions[pos.product] = pos
        self._meta[pos.product] = meta
        self._atr_now[pos.product] = float(atr_entry)
        self._confirm.pop(pos.product, None)
        return pos

    # -- 1H 结算：保本、吊灯、时间止损、节前处理 -----------------------------
    def on_bar_close(
        self,
        bar: Bar,
        atr_now: float,
        *,
        next_trading_day: int | None = None,
        t_bars: int | None = None,
        atr_updated: bool = True,
    ) -> str | None:
        """结算时更新止损（作用于下一根），并在满足条件时返回离场原因（设计 §4.6）。

        `atr_updated=False` 表示该根不是风险标尺周期的结算根（`risk_period = h4` 策略的 1H 根）：
        此时吊灯的 `ATR_r_now` 沿用上一个 H4 结算值（`mfe_price` 仍按每根 1H 更新）。
        """
        pos = self.positions.get(bar.product)
        if pos is None or pos.phase not in OPEN_PHASES:
            return None
        meta = self._meta[bar.product]
        stops = self._cfg.settings.stops
        if pos.risk_period == "h4" and not atr_updated:
            atr_used = self._atr_now.get(bar.product, float(pos.entry_atr))
        else:
            self._atr_now[bar.product] = float(atr_now)
            atr_used = float(atr_now)

        # 入场根参与 MFE/MAE 统计
        if pos.direction > 0:
            pos.mfe_price = max(pos.mfe_price, float(bar.high))
            pos.mae_price = min(pos.mae_price, float(bar.low))
        else:
            pos.mfe_price = min(pos.mfe_price, float(bar.low))
            pos.mae_price = max(pos.mae_price, float(bar.high))
        if int(bar.volume) > 0:  # bars_held 只计有成交的已结算 1H
            pos.bars_held += 1

        if pos.phase == INITIAL and self.mfe_r(pos) >= float(stops.breakeven_r):
            pos.phase = BREAKEVEN
            self._tighten(pos, self.breakeven_price(pos, meta))

        if pos.phase in (BREAKEVEN, TRAILING):
            chandelier = self.chandelier_price(pos, atr_used, meta)
            breakeven = self.breakeven_price(pos, meta)
            beyond = chandelier > breakeven if pos.direction > 0 else chandelier < breakeven
            if pos.phase == BREAKEVEN and beyond:
                pos.phase = TRAILING
            self._tighten(pos, chandelier)
            ladder = self.ladder_price(pos, meta)
            if ladder is not None:
                if pos.ladder_stop is None or (
                    ladder > float(pos.ladder_stop) if pos.direction > 0
                    else ladder < float(pos.ladder_stop)
                ):
                    pos.ladder_stop = float(ladder)
                self._tighten(pos, float(pos.ladder_stop))

        if (
            t_bars is not None
            and pos.bars_held >= int(t_bars)
            and self.mfe_r(pos) < float(stops.time_stop_mfe_r)
        ):
            return self.mark_exit(pos.product, EXIT_TIME)

        if next_trading_day is not None and pos.phase == INITIAL:
            closed_days = natural_day_gap(bar.trading_day, next_trading_day) - 1
            clock_text = from_ns(int(bar.datetime)).strftime("%H:%M")
            holiday_gap = int(self._cfg.settings.risk.holiday_min_closed_days)
            if closed_days >= holiday_gap and clock_text >= str(stops.holiday_exit_time):
                return self.mark_exit(pos.product, EXIT_HOLIDAY)
        return None

    # -- 实时价格触发 -------------------------------------------------------
    def on_price(self, snapshot: PriceSnapshot) -> bool:
        """实时止损触发（设计 §4.6）：盘口确认或 last_price 连续 N 次越过。"""
        pos = self.positions.get(snapshot.product)
        if pos is None or pos.phase not in OPEN_PHASES:
            return False
        last = float(snapshot.last_price)
        if not math.isfinite(last):
            return False
        stop = float(pos.stop)
        hit = last <= stop if pos.direction > 0 else last >= stop
        if not hit:
            self._confirm[snapshot.product] = 0
            return False
        self._confirm[snapshot.product] = self._confirm.get(snapshot.product, 0) + 1
        needed = int(self._cfg.settings.stops.trigger_confirm_updates)
        if pos.direction > 0:
            bid = self._valid(snapshot.bid_price1, snapshot.lower_limit, upper=False)
            confirmed = bid is None or float(bid) <= stop
        else:
            ask = self._valid(snapshot.ask_price1, snapshot.upper_limit, upper=True)
            confirmed = ask is None or float(ask) >= stop
        if confirmed or self._confirm[snapshot.product] >= needed:
            self._confirm[snapshot.product] = 0
            self.mark_exit(snapshot.product, EXIT_STOP)
            return True
        return False

    @staticmethod
    def _valid(price: float | None, limit: float | None, *, upper: bool) -> float | None:
        """盘口价格有效性：None / NaN / ≤ 0 / 越过涨跌停价均视为无效（设计 §4.6）。"""
        if price is None:
            return None
        value = float(price)
        if not math.isfinite(value) or value <= 0.0:
            return None
        if limit is not None and math.isfinite(float(limit)):
            if upper and value >= float(limit):
                return None
            if not upper and value <= float(limit):
                return None
        return value

    # -- 阶段与离场 ---------------------------------------------------------
    def mark_exit(self, product: str, reason: str) -> str:
        """进入 PENDING_EXIT 并记录离场原因（等待 Executor 平仓成交）。"""
        pos = self.positions[product]
        pos.phase = PENDING_EXIT
        pos.exit_reason = reason
        return reason

    def close(self, product: str, reason: str | None = None) -> PositionState | None:
        """平仓成交 → CLOSED；止损类离场同时启动冷却期。"""
        pos = self.positions.get(product)
        if pos is None:
            return None
        pos.phase = CLOSED
        pos.phase_before_roll = ""
        if reason:
            pos.exit_reason = reason
        # 设计 §4.6「冷却期」：任何原因平仓后同策略同品种 cooldown_bars 根 1H 内不再开仓
        self.start_cooldown(pos.strategy, product)
        return pos

    def open_positions(self) -> list[PositionState]:
        return [pos for pos in self.positions.values() if pos.phase in OPEN_PHASES]

    # -- 换月（设计 §6.2） --------------------------------------------------
    def start_roll(self, plan: RollPlan) -> PositionState | None:
        """换月计划执行：记录原阶段并进入 ROLLING。"""
        pos = self.positions.get(plan.product)
        if pos is None or pos.phase not in OPEN_PHASES:
            return None
        pos.phase_before_roll = pos.phase
        pos.phase = ROLLING
        return pos

    def on_roll_filled(self, product: str, old_fill: Fill, new_fill: Fill) -> PositionState | None:
        """新腿成交：价格整体平移，R 金额不变，阶段回到 `phase_before_roll`（设计 §6.2）。"""
        pos = self.positions.get(product)
        if pos is None or pos.phase != ROLLING:
            return None
        shift = float(new_fill.price) - float(old_fill.price)
        pos.entry_price += shift
        pos.initial_stop += shift
        pos.stop += shift
        pos.mfe_price += shift
        pos.mae_price += shift
        if pos.ladder_stop is not None:  # 换月时阶梯止损同步平移（§4.6、§6.2）
            pos.ladder_stop = float(pos.ladder_stop) + shift
        pos.symbol = str(new_fill.symbol)
        pos.order_ids.extend([str(old_fill.order_id), str(new_fill.order_id)])
        pos.phase = pos.phase_before_roll or INITIAL
        pos.phase_before_roll = ""
        pos.roll_count += 1
        return pos

    def abort_roll(self, product: str) -> str:
        """新腿放弃 → CLOSED + ROLL_ABORT（设计 §4.6 状态图）。"""
        pos = self.positions.get(product)
        if pos is None:
            return ""
        pos.phase = CLOSED
        pos.phase_before_roll = ""
        pos.exit_reason = EXIT_ROLL_ABORT
        return EXIT_ROLL_ABORT

    # -- 冷却期 -------------------------------------------------------------
    def start_cooldown(self, strategy: str, product: str) -> int:
        bars = int(self._cfg.settings.stops.cooldown_bars)
        self._cooldown[(strategy, product)] = bars
        return bars

    def tick_cooldown(self, product: str | None = None) -> None:
        """每根已结算 1H 递减一次冷却期（`product` 为空时递减全部）。"""
        for key in list(self._cooldown):
            if product is not None and str(key[1]) != str(product):
                continue
            left = self._cooldown[key] - 1
            if left > 0:
                self._cooldown[key] = left
            else:
                self._cooldown.pop(key, None)

    def in_cooldown(self, strategy: str, product: str) -> bool:
        return self._cooldown.get((strategy, product), 0) > 0

    def cooldown_pairs(self) -> frozenset[tuple[str, str]]:
        """当前处于冷却期的 (策略, 品种)，供 `RiskEngine` 第 3 项校验使用（设计 §4.6）。"""
        return frozenset((str(key[0]), str(key[1])) for key in self._cooldown)

    @staticmethod
    def _tighten(pos: PositionState, candidate: float) -> None:
        """止损单调：多头取 max，空头取 min，任何情况下不回退（设计 §4.6）。"""
        if pos.direction > 0:
            pos.stop = max(pos.stop, float(candidate))
        else:
            pos.stop = min(pos.stop, float(candidate))





