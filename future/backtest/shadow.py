"""回测影子账本（设计 §4.7、§7.1、§5.10 第 7 条）。

`HALT_NEW` 期间、策略暂停期间、WATCH 品种与被风控拒绝的 `ENTRY` 信号，按与真实成交
相同的撮合规则（下一次开盘价 ± 滑点、开仓放弃、封板 2 跳容差、成交定止损、入场根起
检查止损）在影子账本中开平仓，按 R 计盈亏；`HALT_NEW → CAUTION` 的「影子账本期间累计
> 0R」与策略恢复的「影子累计 ≥ +2R」都读取本模块写入 `AccountGuard` 的 R。

本模块纯逻辑，不导入 tqsdk；价格一律为所交易具体合约的真实价格（设计 §3.5 第 7 条）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from backtest.costs import CostModel
from cta.broker.base import ContractSpec
from cta.broker.sim import (
    ENTRY_ABANDON,
    entry_fill_price,
    exit_fill_price,
    is_entry_abandoned,
    is_open_at_limit,
    locked_against_entry,
    stop_fill_price,
)
from cta.config import Config
from cta.guard import AccountGuard
from cta.models import Bar
from cta.stops import ContractMeta, StopManager
from cta.universe import is_limit_locked

#: 影子账本平仓原因（设计 §4.7）。
SHADOW_STOP = "SHADOW_STOP"
SHADOW_EXIT = "SHADOW_EXIT"
SHADOW_END = "SHADOW_END"


@dataclass
class ShadowPosition:
    """一笔影子持仓（1 手，设计 §4.7）。"""

    strategy: str
    product: str
    symbol: str
    direction: int
    entry_price: float
    entry_time: int
    entry_trading_day: int
    stop: float
    stop_dist: float
    r_money: float
    multiplier: float
    commission_entry: float
    atr: float
    reason: str = ""


@dataclass
class ShadowPending:
    """等待下一次开盘撮合的影子开仓意图（设计 §7.1「成交」）。"""

    strategy: str
    product: str
    symbol: str
    direction: int
    ref_price: float
    stop_dist: float
    atr: float
    bar_datetime: int
    reason: str = ""
    risk_period: str = "1h"
    scale: str = "normal"
    ladder_step: float | None = None


@dataclass
class ShadowLedger:
    """影子账本（设计 §4.7）：与真实成交同一撮合规则，按 R 记账并回写 AccountGuard。"""

    cfg: Config
    cost: CostModel
    guard: AccountGuard
    spec_of: object  # Callable[[str], ContractSpec]
    positions: dict[str, ShadowPosition] = field(default_factory=dict)
    pending: dict[str, ShadowPending] = field(default_factory=dict)
    pending_exits: dict[str, int] = field(default_factory=dict)
    trades: list[dict] = field(default_factory=list)
    abandons: list[dict] = field(default_factory=list)
    blocked: list[dict] = field(default_factory=list)
    #: 影子仓位的止损状态机（设计 §4.7：与真实持仓同一 §4.6 管理），与真实持仓互不影响。
    stops: StopManager | None = None

    def __post_init__(self) -> None:
        if self.stops is None:
            self.stops = StopManager(self.cfg)

    # -- 查询 ---------------------------------------------------------------
    def has(self, product: str) -> bool:
        return str(product) in self.positions

    def pending_items(self) -> list[tuple[str, str]]:
        """待撮合影子的 (product, symbol) 列表，供引擎取该根真实 K 线。"""
        return [(item.product, item.symbol) for item in self.pending.values()]

    def position_of(self, product: str) -> ShadowPosition | None:
        return self.positions.get(str(product))

    # -- 开仓 ---------------------------------------------------------------
    def submit(
        self,
        *,
        strategy: str,
        product: str,
        symbol: str,
        direction: int,
        ref_price: float,
        stop_dist: float,
        atr: float,
        bar_datetime: int,
        reason: str = "",
        risk_period: str = "1h",
        scale: str = "normal",
        ladder_step: float | None = None,
    ) -> bool:
        """登记一条被拒 `ENTRY` 的影子开仓；同一品种已有影子仓位或待开仓时忽略。"""
        product, symbol = str(product), str(symbol)
        if product in self.positions or product in self.pending:
            return False
        self.pending[product] = ShadowPending(
            strategy=str(strategy),
            product=product,
            symbol=symbol,
            direction=int(direction),
            ref_price=float(ref_price),
            stop_dist=float(stop_dist),
            atr=float(atr),
            bar_datetime=int(bar_datetime),
            reason=str(reason),
            risk_period=str(risk_period),
            scale=str(scale),
            ladder_step=ladder_step,
        )
        return True

    def on_open(
        self,
        bars: dict[str, Bar],
        *,
        limits: dict[str, tuple[float | None, float | None]] | None = None,
        session_open: dict[str, bool] | None = None,
        dt: int = 0,
    ) -> list[dict]:
        """下一次 1H 开盘撮合影子开仓（与 `SimBroker` 同一规则，设计 §7.1）。"""
        limits = limits or {}
        session_open = session_open or {}
        for product, item in list(self.pending.items()):
            bar = bars.get(item.symbol)
            if bar is None:
                continue
            spec: ContractSpec = self.spec_of(item.symbol)  # type: ignore[operator]
            limit = limits.get(item.symbol, (None, None))
            if (
                locked_against_entry(
                    bar, item.direction, limit, spec.price_tick,
                    self.cfg.universe.rules.limit_lock_tol_ticks,
                )
                or is_open_at_limit(
                    bar.open, item.direction, limit, spec.price_tick,
                    self.cfg.universe.rules.open_limit_abandon_ticks,
                )
                or is_entry_abandoned(
                    bar.open, item.ref_price, item.atr, self.cfg.settings.execution.abandon_dev_atr
                )
            ):
                self.abandons.append(
                    {"product": product, "reason": ENTRY_ABANDON, "trading_day": int(bar.trading_day)}
                )
                self.pending.pop(product, None)
                continue
            commission = float(
                self.cost.commission(
                    product, float(bar.open), spec.multiplier, "OPEN",
                    symbol=item.symbol, is_close_today=False,
                ).commission
            )
            slip = self.cost.slip_ticks(
                "entry", session_open=bool(session_open.get(product, False)), ticks=spec.price_tick
            )
            price = entry_fill_price(bar.open, item.direction, slip, spec.price_tick)
            fee = float(
                self.cost.roundtrip_fee(
                    product, float(price), float(spec.multiplier), symbol=item.symbol
                )
            )
            meta = ContractMeta(
                price_tick=float(spec.price_tick),
                multiplier=float(spec.multiplier),
                roundtrip_fee=fee,
            )
            state = self.stops.on_shadow_fill(  # type: ignore[union-attr]
                product=product,
                symbol=item.symbol,
                strategy=item.strategy,
                direction=int(item.direction),
                entry_price=float(price),
                stop_dist=float(item.stop_dist),
                atr_entry=float(item.atr),
                meta=meta,
                trading_day=int(bar.trading_day),
                entry_time=int(dt or bar.datetime),
                scale=item.scale,
                risk_period=item.risk_period,
                ladder_step=item.ladder_step,
            )
            self.positions[product] = ShadowPosition(
                strategy=item.strategy,
                product=product,
                symbol=item.symbol,
                direction=int(item.direction),
                entry_price=float(price),
                entry_time=int(dt or bar.datetime),
                entry_trading_day=int(bar.trading_day),
                stop=float(state.stop),
                stop_dist=float(item.stop_dist),
                # 设计 §4.6「1R 金额」：与真实持仓同一口径（含止损滑点与往返手续费，D-73）。
                r_money=float(state.r_money),
                multiplier=float(spec.multiplier),
                commission_entry=commission,
                atr=float(item.atr),
                reason=item.reason,
            )
            self.pending.pop(product, None)
        return []

    # -- 持仓更新与平仓 -------------------------------------------------------
    def on_bar(
        self,
        product: str,
        bar: Bar | None,
        limits: tuple[float | None, float | None] = (None, None),
        *,
        dt: int = 0,
        atr_now: float | None = None,
        t_bars: int | None = None,
        next_trading_day: int | None = None,
    ) -> list[dict]:
        """每根 1H 检查影子持仓止损（设计 §7.1「成交」：入场根起、跳空按开盘价）。

        未触发止损时按 §4.6 更新影子仓位的止损（保本、吊灯、阶梯、时间止损；设计 §4.7 DC-14），
        时间止损或节前处理返回离场原因时登记下一根开盘平仓。
        """
        pos = self.positions.get(str(product))
        if pos is None or bar is None:
            return []
        hit = bar.low <= pos.stop if pos.direction > 0 else bar.high >= pos.stop
        if not hit:
            self._manage_stop(
                str(product),
                bar,
                atr_now=atr_now,
                t_bars=t_bars,
                next_trading_day=next_trading_day,
            )
            return []
        spec: ContractSpec = self.spec_of(pos.symbol)  # type: ignore[operator]
        slip = self.cost.slip_ticks("stop", ticks=spec.price_tick)
        price = stop_fill_price(bar.open, pos.stop, pos.direction, slip, spec.price_tick)
        return self._close(str(product), price, dt or bar.datetime, int(bar.trading_day), SHADOW_STOP)

    def _manage_stop(
        self,
        product: str,
        bar: Bar,
        *,
        atr_now: float | None,
        t_bars: int | None,
        next_trading_day: int | None = None,
    ) -> None:
        """按 §4.6 更新影子仓位止损（设计 §4.7）：只向有利方向移动，返回值只用于离场原因。"""
        state = self.stops.positions.get(product)  # type: ignore[union-attr]
        pos = self.positions.get(product)
        if state is None or pos is None or atr_now is None or not math.isfinite(float(atr_now)):
            return
        if float(atr_now) <= 0.0:
            return
        reason = self.stops.on_bar_close(  # type: ignore[union-attr]
            Bar(
                product=state.product,
                period=bar.period,
                datetime=bar.datetime,
                trading_day=bar.trading_day,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
                open_oi=bar.open_oi,
                close_oi=bar.close_oi,
                contract=bar.contract,
            ),
            float(atr_now),
            t_bars=t_bars,
            next_trading_day=next_trading_day,
        )
        if reason:
            # 时间止损 / 节前处理：与策略离场同一路径，下一根开盘平掉影子仓位（不反手）。
            self.pending_exits[product] = int(pos.direction)
            return
        pos.stop = float(state.stop)

    def request_exit(self, strategy: str, product: str, direction: int) -> bool:
        """策略 `EXIT` 或反向 `ENTRY` 信号 → 下一次开盘平掉对应影子仓位（不反手）。"""
        pos = self.positions.get(str(product))
        if pos is None or pos.strategy != str(strategy) or int(pos.direction) != int(direction):
            return False
        self.pending_exits[str(product)] = int(direction)
        return True

    def on_open_exits(
        self,
        bars: dict[str, Bar],
        *,
        limits: dict[str, tuple[float | None, float | None]] | None = None,
        dt: int = 0,
    ) -> list[dict]:
        """下一次开盘执行影子平仓（与策略平仓同一滑点口径，设计 §7.1）。"""
        limits = limits or {}
        out: list[dict] = []
        for product, direction in list(self.pending_exits.items()):
            pos = self.positions.get(product)
            if pos is None or int(pos.direction) != int(direction):
                self.pending_exits.pop(product, None)
                continue
            bar = bars.get(pos.symbol)
            if bar is None:
                continue
            up, down = limits.get(pos.symbol, (None, None))
            spec: ContractSpec = self.spec_of(pos.symbol)  # type: ignore[operator]
            if is_limit_locked(
                bar.high, bar.low, spec.price_tick, up, down,
                tol_ticks=float(self.cfg.universe.rules.limit_lock_tol_ticks),
            ):
                self.blocked.append({"product": product, "reason": "LIMIT_BLOCKED"})
                continue
            slip = self.cost.slip_ticks("exit", ticks=spec.price_tick)
            price = exit_fill_price(bar.open, pos.direction, slip, spec.price_tick)
            out.extend(self._close(product, price, dt or bar.datetime, int(bar.trading_day), SHADOW_EXIT))
            self.pending_exits.pop(product, None)
        return out

    def close_remaining(self, price_of, *, dt: int = 0) -> list[dict]:
        """运行结束时按最后已知收盘价结清影子仓位（只影响恢复路径的 R 统计）。"""
        out: list[dict] = []
        for product, pos in list(self.positions.items()):
            price = price_of(pos.symbol)
            if price is None or not math.isfinite(float(price)):
                price = pos.entry_price
            out.extend(self._close(product, float(price), dt, int(pos.entry_trading_day), SHADOW_END))
        return out

    # -- 内部 ---------------------------------------------------------------
    def _close(
        self, product: str, price: float, dt: int, trading_day: int, reason: str
    ) -> list[dict]:
        pos = self.positions.pop(str(product), None)
        if pos is None:
            return []
        self.stops.close(str(product))  # type: ignore[union-attr]
        is_today = int(trading_day) == int(pos.entry_trading_day)
        offset = "CLOSETODAY" if is_today else "CLOSE"
        commission = float(
            self.cost.commission(
                pos.product, float(price), float(pos.multiplier), offset,
                symbol=pos.symbol, is_close_today=is_today,
            ).commission
        )
        gross = pos.direction * (float(price) - pos.entry_price) * float(pos.multiplier)
        pnl = float(gross) - float(pos.commission_entry) - commission
        r_multiple = float(pnl) / float(pos.r_money) if pos.r_money > 0 else 0.0
        record = {
            "strategy": pos.strategy,
            "product": pos.product,
            "symbol": pos.symbol,
            "direction": int(pos.direction),
            "entry_time": int(pos.entry_time),
            "exit_time": int(dt),
            "entry_trading_day": int(pos.entry_trading_day),
            "exit_trading_day": int(trading_day),
            "exit_price": float(price),
            "pnl": float(pnl),
            "r_multiple": float(r_multiple),
            "exit_reason": str(reason),
        }
        self.trades.append(record)
        # 设计 §4.7：HALT_NEW 恢复读影子账本期间累计 R；策略暂停恢复读策略影子累计 R。
        self.guard.on_shadow_result(float(r_multiple))
        self.guard.on_trade_result(pos.strategy, float(r_multiple), shadow=True)
        return [record]

    def summary(self) -> dict:
        return {
            "trades": len(self.trades),
            "open": sorted(self.positions),
            "pending": sorted(self.pending),
            "abandons": len(self.abandons),
            "blocked": len(self.blocked),
            "r_total": float(sum(float(item["r_multiple"]) for item in self.trades)),
        }
