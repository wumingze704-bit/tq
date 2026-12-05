"""信号仲裁与仓位互斥：先退出后开仓、品种锁、槽位排序与逐笔校验。

设计 §5.10 信号仲裁与仓位互斥、§5.11 尺度切换规则。纯逻辑模块，不导入 tqsdk。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Mapping, Sequence

from cta.config import Config, SCALE_RANK
from cta.models import OrderIntent, Signal
from cta.risk import OrderFacts, RiskContext, RiskEngine, RiskState
from cta.stops import EXIT_STRATEGY
from cta.strategies.base import ENTRY, EXIT

CONSERVATIVE = "conservative"

# 仲裁结论（写入影子账本，供统计被过滤的收益）
IGNORE_OWNER = "IGNORE_OTHER_OWNER"
IGNORE_REVERSE = "IGNORE_REVERSE_HELD"
DROP_CONFLICT = "DROP_OPPOSITE_ENTRY"
IGNORE_LOWER_PRIORITY = "IGNORE_LOWER_PRIORITY"
REJECT_RISK = "REJECT_RISK"


@dataclass
class ArbitrationContext:
    """一次结算时刻的仲裁上下文（设计 §5.10、§5.11）。"""

    state: RiskState
    symbols: Mapping[str, str]
    facts: Mapping[str, OrderFacts]
    universe: Mapping[str, str] = field(default_factory=dict)
    guard_state: str = "NORMAL"
    conditional: bool = False
    paused: bool = False
    strategy_allow_open: Mapping[str, bool] = field(default_factory=dict)
    strategy_max_slots: Mapping[str, int] = field(default_factory=dict)
    strategy_scale_cap: Mapping[str, str] = field(default_factory=dict)
    cluster_overrides: Mapping[str, str] | None = None
    overlay_max_products: int | None = None
    fuse_global_block: bool = False
    fuse_blocked_products: frozenset[str] = frozenset()
    equity_ref: float | None = None                       # E_ref（02 §4.4）：比例限额的唯一口径
    correlation_pairs: frozenset[frozenset[str]] = frozenset()  # 月度相关对（02 §4.3）
    strategy_cooldown: frozenset[tuple[str, str]] = frozenset()  # 冷却中的 (策略, 品种)（02 §4.6）

    def risk_context(self) -> RiskContext:
        return RiskContext(
            state=self.state,
            guard_state=self.guard_state,
            paused=self.paused,
            fuse_global_block=self.fuse_global_block,
            fuse_blocked_products=self.fuse_blocked_products,
            universe=self.universe,
            conditional=self.conditional,
            overlay_max_products=self.overlay_max_products,
            strategy_allow_open=self.strategy_allow_open,
            strategy_max_slots=self.strategy_max_slots,
            cluster_overrides=self.cluster_overrides,
            equity_ref=self.equity_ref,
            correlation_pairs=self.correlation_pairs,
        )


@dataclass
class ShadowRecord:
    """被忽略 / 被拒绝信号的影子账本条目（设计 §5.10 第 7 条）。"""

    signal_id: str
    strategy: str
    product: str
    direction: int
    kind: str
    reason: str
    ref_price: float
    atr: float
    bar_datetime: int


class Portfolio:
    """信号仲裁与仓位互斥（设计 §5.10）。"""

    def __init__(self, cfg: Config, risk: RiskEngine) -> None:
        self._cfg = cfg
        self._risk = risk
        self.shadow: list[ShadowRecord] = []
        self.scale_usage: dict[str, dict[str, int]] = {}

    # -- 查询 ---------------------------------------------------------------
    def owner(self, product: str, state: RiskState) -> str | None:
        item = state.held.get(product)
        return None if item is None else item.strategy

    def slots_used(self, state: RiskState, strategy: str | None = None) -> int:
        if strategy is None:
            return len(state.held)
        return sum(1 for item in state.held.values() if item.strategy == strategy)

    def priority(self, strategy: str) -> float:
        block = self._cfg.strategies.strategies.get(strategy)
        value = None if block is None else block.priority
        return float(self._cfg.settings.portfolio.priority_base if value is None else value)

    def resolve_scale(self, strategy: str, ctx: ArbitrationContext) -> str:
        """尺度切换（设计 §5.11）：CAUTION/conditional 强制保守，overlay 只能更保守。"""
        block = self._cfg.strategies.strategies.get(strategy)
        scale = "normal" if block is None or block.scale is None else str(block.scale)
        if ctx.guard_state == "CAUTION" or ctx.conditional:
            scale = CONSERVATIVE
        cap = ctx.strategy_scale_cap.get(strategy)
        if cap in SCALE_RANK and SCALE_RANK[cap] < SCALE_RANK[scale]:
            scale = cap
        return scale

    def rank(self, signal: Signal) -> float:
        """`rank = (priority_base − priority) × priority_weight + score × score_weight`。"""
        cfg = self._cfg.settings.portfolio
        return (
            (float(cfg.priority_base) - self.priority(signal.strategy)) * float(cfg.priority_weight)
            + float(signal.score) * float(cfg.score_weight)
        )

    # -- 仲裁 ---------------------------------------------------------------
    def arbitrate(self, signals: Sequence[Signal], ctx: ArbitrationContext) -> list[OrderIntent]:
        """先退出后开仓（设计 §5.10 第 1~7 条），返回通过校验的委托意图。"""
        intents: list[OrderIntent] = []
        intents.extend(self._handle_exits(signals, ctx))
        intents.extend(self._handle_entries(signals, ctx))
        return intents

    def _handle_exits(self, signals: Sequence[Signal], ctx: ArbitrationContext) -> list[OrderIntent]:
        out: list[OrderIntent] = []
        state = ctx.state
        for signal in signals:
            if signal.kind != EXIT:
                continue
            owner = self.owner(signal.product, state)
            if owner is None or owner != signal.strategy:
                # 品种锁：只有持有者策略、StopManager 与 AccountGuard 可以平仓
                self._record(signal, IGNORE_OWNER)
                continue
            symbol = ctx.symbols.get(signal.product, "")
            if not symbol:
                self._record(signal, IGNORE_OWNER)
                continue
            out.append(
                OrderIntent(
                    intent_id=signal.signal_id,
                    product=signal.product,
                    symbol=symbol,
                    action="CLOSE",
                    direction=int(signal.direction),
                    ref_price=float(signal.ref_price),
                    stop_dist=0.0,
                    strategy=signal.strategy,
                    scale=signal.scale,
                    risk_period=signal.risk_period,
                    risk_atr=float(signal.atr),
                    ladder_step=None,
                    reason=signal.reason or EXIT_STRATEGY,
                )
            )
            # 先退出后开仓：立即释放槽位与 Heat（保证金由账户读数维护）
            self._risk.on_close(state, signal.product)
        return out

    def _handle_entries(self, signals: Sequence[Signal], ctx: ArbitrationContext) -> list[OrderIntent]:
        state = ctx.state
        grouped: dict[str, list[Signal]] = {}
        for signal in signals:
            if signal.kind != ENTRY:
                continue
            owner = self.owner(signal.product, state)
            if owner is not None:
                if owner != signal.strategy:
                    self._record(signal, IGNORE_OWNER)  # 品种锁
                    continue
                # 反向信号不反手；同向不重复开仓
                reason = IGNORE_REVERSE if state.held[signal.product].direction != signal.direction else IGNORE_OWNER
                self._record(signal, reason)
                continue
            if signal.product in state.pending_products:
                self._record(signal, IGNORE_LOWER_PRIORITY)
                continue
            grouped.setdefault(signal.product, []).append(signal)

        survivors: list[Signal] = []
        for product, group in grouped.items():
            del product
            if len({item.direction for item in group}) > 1:
                for item in group:
                    self._record(item, DROP_CONFLICT)  # 同品种同批反向 → 全部丢弃
                continue
            ordered = sorted(group, key=lambda item: self._order_key(item, ctx))
            survivors.append(ordered[0])
            for lower in ordered[1:]:
                self._record(lower, IGNORE_LOWER_PRIORITY)

        out: list[OrderIntent] = []
        risk_ctx = ctx.risk_context()
        for signal in sorted(survivors, key=lambda item: self._order_key(item, ctx)):
            facts = ctx.facts.get(signal.product)
            symbol = ctx.symbols.get(signal.product, "")
            if facts is None or not symbol:
                self._record(signal, IGNORE_OWNER)
                continue
            if not bool(ctx.strategy_allow_open.get(signal.strategy, True)):
                self._record(signal, IGNORE_OWNER)
                continue
            intent = OrderIntent(
                intent_id=signal.signal_id,
                product=signal.product,
                symbol=symbol,
                action="OPEN",
                direction=int(signal.direction),
                ref_price=float(signal.ref_price),
                stop_dist=float(signal.stop_dist or 0.0),
                strategy=signal.strategy,
                scale=signal.scale,
                risk_period=signal.risk_period,
                risk_atr=float(signal.atr),
                ladder_step=signal.ladder_step,
                reason=signal.reason,
            )
            check = self._risk.check(
                intent, self._facts_for(signal, facts, ctx), risk_ctx
            )
            if check.ok:
                self.record_scale(signal.strategy, self.resolve_scale(signal.strategy, ctx))
                out.append(intent)
            else:
                self._record(signal, f"{REJECT_RISK}:{check.reason}")
        return out

    # -- 内部工具 -----------------------------------------------------------
    def _facts_for(self, signal: Signal, facts: OrderFacts, ctx: ArbitrationContext) -> OrderFacts:
        return replace(
            facts,
            product=signal.product,
            direction=int(signal.direction),
            strategy=signal.strategy,
            stop_dist=float(signal.stop_dist or facts.stop_dist),
            cooldown=(str(signal.strategy), str(signal.product)) in ctx.strategy_cooldown,
        )

    def _order_key(self, signal: Signal, ctx: ArbitrationContext) -> tuple[float, float, float, str]:
        """排序（设计 §5.13 第 5 条）：rank 降序；并列按 risk_money、margin_est、品种代码字典序。"""
        facts = ctx.facts.get(signal.product)
        if facts is None:
            return (-self.rank(signal), 0.0, 0.0, signal.product)
        risk_money = self._risk.risk_money(self._facts_for(signal, facts, ctx))
        return (-self.rank(signal), risk_money, float(facts.margin_est), signal.product)

    def record_scale(self, strategy: str, scale: str) -> None:
        """记录实际使用的尺度（设计 §5.14：报告各策略尺度的时间占比与笔数占比）。"""
        bucket = self.scale_usage.setdefault(strategy, {})
        bucket[scale] = bucket.get(scale, 0) + 1

    def reject(self, signal: Signal, reason: str) -> ShadowRecord:
        """记录进入仲裁前即被拒绝的信号（设计 §5.10 第 7 条影子账本）。

        用于成本/保证金等校验失败的情形（设计 §7.2：校验失败的信号与实盘一样被拒绝），
        与 `_handle_exits` / `_handle_entries` 的拒绝记录同口径。
        """
        return self._record(signal, reason)

    def _record(self, signal: Signal, reason: str) -> ShadowRecord:
        record = ShadowRecord(
            signal_id=signal.signal_id,
            strategy=signal.strategy,
            product=signal.product,
            direction=int(signal.direction),
            kind=signal.kind,
            reason=reason,
            ref_price=float(signal.ref_price),
            atr=float(signal.atr),
            bar_datetime=int(signal.bar_datetime),
        )
        self.shadow.append(record)
        return record

    def last_reason(self) -> str | None:
        return self.shadow[-1].reason if self.shadow else None


