"""开仓前校验管线（RiskEngine）：15 项顺序校验，任一失败即拒绝并记录 reject_reason。

设计 §4.5 开仓前校验管线；槽位上限按 §4.4 末尾取 min（档位、CAUTION、conditional、overlay）。
全部为纯逻辑：不导入 tqsdk，账户与行情状态由调用方以结构化参数注入。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Mapping

from cta.config import Config
from cta.universe import ACTIVE, check_group_limits

# 拒绝原因编号（写入 journal 与影子账本）
R_SYSTEM = "SYSTEM_STATE"
R_UNIVERSE = "UNIVERSE"
R_PRODUCT_LOCK = "PRODUCT_LOCK"
R_SLOTS = "GLOBAL_SLOTS"
R_STRATEGY_SLOTS = "STRATEGY_SLOTS"
R_SECTOR = "SECTOR_LIMIT"
R_LOT_MARGIN = "PER_LOT_MARGIN"
R_MARGIN_TOTAL = "MARGIN_TOTAL"
R_RISK_MONEY = "RISK_MONEY"
R_HEAT = "HEAT"
R_STOP_DIST = "STOP_DISTANCE"
R_MARKET = "MARKET_STATE"
R_ROLL = "ROLL_WINDOW"
R_HOLIDAY = "HOLIDAY"
R_AVAILABLE = "AVAILABLE"

CHECK_ORDER = (
    R_SYSTEM, R_UNIVERSE, R_PRODUCT_LOCK, R_SLOTS, R_STRATEGY_SLOTS, R_SECTOR,
    R_LOT_MARGIN, R_MARGIN_TOTAL, R_RISK_MONEY, R_HEAT, R_STOP_DIST, R_MARKET,
    R_ROLL, R_HOLIDAY, R_AVAILABLE,
)


@dataclass(frozen=True)
class CheckResult:
    """单笔校验结论（设计 §4.9）。`reason` 为 None 表示通过。"""

    ok: bool
    reason: str | None
    margin_est: float = 0.0
    risk_money: float = 0.0


@dataclass(frozen=True)
class OrderFacts:
    """单笔意图的市场与成本事实（真实价格，设计 §4.5 单笔风险金额）。"""

    product: str
    direction: int
    price: float
    stop_dist: float
    atr_1h: float
    price_tick: float
    multiplier: float
    margin_est: float
    strategy: str = ""
    open_fee: float = 0.0
    close_fee: float = 0.0
    close_today_fee: float = 0.0
    spread_ticks: float | None = None
    quote_age_s: float | None = None
    in_session: bool = True
    seconds_since_open: float | None = None
    limit_distance_atr: float | None = None
    roll_blocked: bool = False
    holiday_blocked: bool = False

    @property
    def roundtrip_fee(self) -> float:
        """open_fee + max(close_fee, close_today_fee)（设计 §4.5）。"""
        return float(self.open_fee) + max(float(self.close_fee), float(self.close_today_fee))


@dataclass
class Reservation:
    """已占用或已成交的槽位/保证金记录。"""

    intent_id: str
    product: str
    strategy: str
    direction: int
    margin: float
    risk_money: float
    symbol: str = ""


@dataclass
class RiskState:
    """组合层即时状态：持仓、在途、槽位、保证金、Heat（设计 §4.5）。"""

    equity: float
    available: float | None = None
    used_margin: float = 0.0
    held: dict[str, Reservation] = field(default_factory=dict)
    pending: dict[str, Reservation] = field(default_factory=dict)
    cooldown: set[str] = field(default_factory=set)
    strategy_slots: dict[str, int] = field(default_factory=dict)
    heat_money: float = 0.0
    day_loss_blocked: bool = False
    risk_ratio: float = 0.0

    @property
    def pending_margin(self) -> float:
        return float(sum(item.margin for item in self.pending.values()))

    @property
    def pending_products(self) -> set[str]:
        return {item.product for item in self.pending.values()}

    @property
    def held_products(self) -> list[tuple[str, int]]:
        return [(item.product, item.direction) for item in self.held.values()]

    def slots_used(self) -> int:
        return len(self.held) + len(self.pending_products - set(self.held))

    def occupancy(self) -> float:
        return float(self.used_margin) + self.pending_margin


@dataclass
class RiskContext:
    """校验所需的运行上下文：风控状态、市场状态与配置收紧项。"""

    state: RiskState
    guard_state: str = "NORMAL"
    paused: bool = False
    fuse_global_block: bool = False
    fuse_blocked_products: frozenset[str] = frozenset()
    universe: Mapping[str, str] = field(default_factory=dict)
    conditional: bool = False
    overlay_max_products: int | None = None
    strategy_allow_open: Mapping[str, bool] = field(default_factory=dict)
    strategy_max_slots: Mapping[str, int] = field(default_factory=dict)
    cluster_overrides: Mapping[str, str] | None = None

    @property
    def caution(self) -> bool:
        return self.guard_state == "CAUTION"


class RiskEngine:
    """开仓前校验管线（设计 §4.5）：按 CHECK_ORDER 顺序执行，首个失败即拒绝。"""

    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg

    # -- 阈值（全部来自 config，§4.4/§4.5） ---------------------------------
    def tier_limit(self, equity: float) -> int:
        """资金档位给出的最大持仓品种数（设计 §4.4）。"""
        tiers = sorted(self._cfg.settings.position.max_products_tiers)
        limit = tiers[0][1]
        for lower, value in tiers:
            if equity >= lower:
                limit = value
        return int(limit)

    def max_products(self, ctx: RiskContext) -> int:
        """实际上限 = min(档位, CAUTION, conditional, overlay)（设计 §4.4 末尾）。"""
        position = self._cfg.settings.position
        limits = [self.tier_limit(ctx.state.equity)]
        if ctx.caution:
            limits.append(int(position.caution_max_products))
        if ctx.conditional:
            limits.append(int(position.conditional_max_products))
        if ctx.overlay_max_products is not None:
            limits.append(int(ctx.overlay_max_products))
        return min(limits)

    def r_max(self, ctx: RiskContext) -> float:
        """单笔风险上限：NORMAL 为 min(600, 2%E)，CAUTION 为 caution_r_max。"""
        risk = self._cfg.settings.risk
        if ctx.caution:
            return float(risk.caution_r_max)
        return float(min(risk.per_trade_cap, risk.per_trade_pct * ctx.state.equity))

    def heat_cap(self, ctx: RiskContext) -> float:
        risk = self._cfg.settings.risk
        pct = risk.caution_heat_pct if ctx.caution else risk.heat_pct
        return float(pct) * float(ctx.state.equity)

    def risk_money(self, facts: OrderFacts) -> float:
        """(stop_dist + slip_stop_ticks × tick) × multiplier + roundtrip_fee（设计 §4.5）。"""
        slip = float(self._cfg.costs.default.slip_stop_ticks)
        return (
            (float(facts.stop_dist) + slip * float(facts.price_tick)) * float(facts.multiplier)
            + facts.roundtrip_fee
        )

    # -- 校验 ---------------------------------------------------------------
    def check(self, intent, facts: OrderFacts, ctx: RiskContext) -> CheckResult:
        """按 §4.5 顺序校验；通过时立即占用槽位、保证金与 Heat。"""
        state = ctx.state
        risk_cfg = self._cfg.settings.risk
        equity = float(state.equity)
        margin = float(facts.margin_est)
        risk_money = self.risk_money(facts)

        def fail(reason: str) -> CheckResult:
            return CheckResult(False, reason, margin, risk_money)

        # 1 系统状态
        if state.day_loss_blocked:
            return fail(f"{R_SYSTEM}:day_loss")
        if state.risk_ratio >= float(risk_cfg.risk_ratio_halt):
            return fail(f"{R_SYSTEM}:risk_ratio")
        if ctx.guard_state not in ("NORMAL", "CAUTION"):
            return fail(f"{R_SYSTEM}:guard_{ctx.guard_state.lower()}")
        if ctx.paused:
            return fail(f"{R_SYSTEM}:pause")
        if ctx.fuse_global_block:
            return fail(f"{R_SYSTEM}:fuse_global")
        if facts.product in ctx.fuse_blocked_products:
            return fail(f"{R_SYSTEM}:fuse_product")

        # 2 交易池
        status = ctx.universe.get(facts.product)
        if status != ACTIVE:
            return fail(f"{R_UNIVERSE}:{status or 'unknown'}")

        # 3 品种锁（无持仓、无在途、不在冷却期）
        if facts.product in state.held:
            return fail(f"{R_PRODUCT_LOCK}:held")
        if facts.product in state.pending_products:
            return fail(f"{R_PRODUCT_LOCK}:pending")
        if facts.product in state.cooldown:
            return fail(f"{R_PRODUCT_LOCK}:cooldown")

        # 4 全局槽位
        if state.slots_used() >= self.max_products(ctx):
            return fail(R_SLOTS)

        # 5 策略槽位与 allow_open
        strategy = facts.strategy
        if not bool(ctx.strategy_allow_open.get(strategy, True)):
            return fail(f"{R_STRATEGY_SLOTS}:allow_open_false")
        max_slots = ctx.strategy_max_slots.get(strategy)
        if max_slots is not None and state.strategy_slots.get(strategy, 0) >= int(max_slots):
            return fail(R_STRATEGY_SLOTS)

        # 6 板块限额（§4.3）
        ok, reason = check_group_limits(
            facts.product, facts.direction, state.held_products,
            self._cfg.universe.products, ctx.cluster_overrides,
        )
        if not ok:
            return fail(f"{R_SECTOR}:{reason}")

        # 7 单手保证金红线
        if margin > float(risk_cfg.per_lot_margin_cap):
            return fail(R_LOT_MARGIN)

        # 8 总保证金（目标 45%，硬上限 50%）
        if equity <= 0:
            return fail(f"{R_MARGIN_TOTAL}:no_equity")
        ratio = (state.occupancy() + margin) / equity
        if ratio > float(risk_cfg.margin_hard_pct):
            return fail(f"{R_MARGIN_TOTAL}:hard")
        if ratio > float(risk_cfg.margin_target_pct):
            return fail(f"{R_MARGIN_TOTAL}:target")

        # 9 单笔风险
        if risk_money > self.r_max(ctx):
            return fail(R_RISK_MONEY)

        # 10 组合 Heat
        if state.heat_money + risk_money > self.heat_cap(ctx):
            return fail(R_HEAT)

        # 11 止损距离下限（≥ 5 跳且 ≥ 1.0 × ATR(1H,20)）
        min_stop = max(
            float(risk_cfg.min_stop_ticks) * float(facts.price_tick),
            float(risk_cfg.min_stop_atr) * float(facts.atr_1h),
        )
        if float(facts.stop_dist) < min_stop:
            return fail(R_STOP_DIST)

        # 12 市场状态（回测：前两项视为通过，涨跌停距离按 §4.2 口径近似）
        if not facts.in_session:
            return fail(f"{R_MARKET}:session")
        if facts.quote_age_s is not None and facts.quote_age_s > float(risk_cfg.quote_fresh_seconds):
            return fail(f"{R_MARKET}:stale")
        if facts.spread_ticks is not None and facts.spread_ticks > float(risk_cfg.max_spread_ticks):
            return fail(f"{R_MARKET}:spread")
        if (
            facts.limit_distance_atr is not None
            and facts.limit_distance_atr < float(risk_cfg.limit_distance_atr)
        ):
            return fail(f"{R_MARKET}:limit_distance")
        if (
            facts.seconds_since_open is not None
            and facts.seconds_since_open < float(risk_cfg.open_delay_seconds)
        ):
            return fail(f"{R_MARKET}:open_delay")

        # 13 换月窗口
        if facts.roll_blocked:
            return fail(R_ROLL)

        # 14 节假日
        if facts.holiday_blocked:
            return fail(R_HOLIDAY)

        # 15 资金余量（开仓后 ≥ 50%E）
        pct = float(risk_cfg.available_min_pct)
        if state.available is None:
            if equity - state.occupancy() - margin < pct * equity:
                return fail(f"{R_AVAILABLE}:estimated")
        elif state.available - margin < pct * equity:
            return fail(f"{R_AVAILABLE}:account")

        self.reserve(state, intent, facts, margin, risk_money)
        return CheckResult(True, None, margin, risk_money)

    # -- 占用与释放 ---------------------------------------------------------
    def reserve(
        self, state: RiskState, intent, facts: OrderFacts, margin: float, risk_money: float
    ) -> Reservation:
        """通过校验即占用槽位、预计保证金与 Heat（设计 §4.5）。"""
        item = Reservation(
            intent_id=str(intent.intent_id),
            product=facts.product,
            strategy=facts.strategy,
            direction=int(intent.direction),
            margin=float(margin),
            risk_money=float(risk_money),
            symbol=str(intent.symbol),
        )
        state.pending[item.intent_id] = item
        state.strategy_slots[item.strategy] = state.strategy_slots.get(item.strategy, 0) + 1
        state.heat_money += item.risk_money
        return item

    def release(self, state: RiskState, intent_id: str) -> Reservation | None:
        """放弃 / 撤单 / 被拒：释放预计保证金与 Heat，槽位归还。"""
        item = state.pending.pop(intent_id, None)
        if item is None:
            return None
        state.heat_money = max(0.0, state.heat_money - item.risk_money)
        self._release_slot(state, item.strategy)
        return item

    def on_fill(
        self, state: RiskState, intent_id: str, *, used_margin_delta: float | None = None
    ) -> Reservation | None:
        """成交：在途转为持仓；`used_margin_delta` 为空表示保证金由账户读数权威维护。"""
        item = state.pending.pop(intent_id, None)
        if item is None:
            return None
        state.held[item.product] = item
        if used_margin_delta is not None:
            state.used_margin += float(used_margin_delta)
        return item

    def on_close(
        self, state: RiskState, product: str, *, cooldown: bool = False
    ) -> Reservation | None:
        """平仓：释放持仓、保证金、Heat 与策略槽位。"""
        item = state.held.pop(product, None)
        if item is None:
            return None
        state.used_margin = max(0.0, state.used_margin - item.margin)
        state.heat_money = max(0.0, state.heat_money - item.risk_money)
        self._release_slot(state, item.strategy)
        state.cooldown.discard(product)
        if cooldown:
            state.cooldown.add(product)
        return item

    def mark_breakeven(self, state: RiskState, product: str) -> Reservation | None:
        """保本后该持仓不再计入组合 Heat（设计 §4.5 第 10 条）。"""
        item = state.held.get(product)
        if item is None or item.risk_money == 0.0:
            return item
        state.heat_money = max(0.0, state.heat_money - item.risk_money)
        updated = replace(item, risk_money=0.0)
        state.held[product] = updated
        return updated

    @staticmethod
    def _release_slot(state: RiskState, strategy: str) -> None:
        if not strategy:
            return
        left = state.strategy_slots.get(strategy, 0) - 1
        if left > 0:
            state.strategy_slots[strategy] = left
        else:
            state.strategy_slots.pop(strategy, None)



