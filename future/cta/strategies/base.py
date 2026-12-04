"""Strategy 接口、信号状态机基类与 StrategyContext 只读上下文。

设计 §5.1 策略接口；通用信号状态机见 §5.1 的状态图。纯逻辑模块，不导入 tqsdk。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Mapping, Protocol

import pandas as pd

from cta.config import Config
from cta.models import Bar, PositionState, Signal
from cta.stops import clip_stop_distance

GATED = "GATED"
IDLE = "IDLE"
ARMED = "ARMED"
TRIGGERED = "TRIGGERED"
IN_POSITION = "IN_POSITION"
COOLDOWN = "COOLDOWN"
STATES = (GATED, IDLE, ARMED, TRIGGERED, IN_POSITION, COOLDOWN)

ENTRY = "ENTRY"
EXIT = "EXIT"

#: 设计 §5.1 状态图允许的迁移
TRANSITIONS: Mapping[str, tuple[str, ...]] = {
    GATED: (IDLE,),
    IDLE: (ARMED, GATED),
    ARMED: (TRIGGERED, IDLE, GATED),
    TRIGGERED: (IN_POSITION, IDLE),
    IN_POSITION: (COOLDOWN,),
    COOLDOWN: (IDLE,),
}


class InvalidTransition(RuntimeError):
    """状态机不允许的迁移（设计 §5.1）。"""


class SignalMachine:
    """通用信号状态机（设计 §5.1）：策略只负责给出迁移条件，不重复实现流转。"""

    def __init__(self) -> None:
        self.state = GATED

    def can(self, target: str) -> bool:
        return target in TRANSITIONS.get(self.state, ())

    def move(self, target: str) -> str:
        if not self.can(target):
            raise InvalidTransition(f"{self.state} → {target} 不允许")
        self.state = target
        return self.state

    def on_context(self, passed: bool) -> str:
        """环境过滤：通过则 GATED → IDLE；失效则 IDLE/ARMED → GATED。"""
        if passed:
            return self.move(IDLE) if self.state == GATED else self.state
        if self.state in (IDLE, ARMED):
            return self.move(GATED)
        return self.state

    def arm(self) -> str:
        return self.move(ARMED)

    def disarm(self) -> str:
        return self.move(IDLE)

    def trigger(self) -> str:
        return self.move(TRIGGERED)

    def on_accepted(self) -> str:
        """组合层接受且成交 → IN_POSITION。"""
        return self.move(IN_POSITION)

    def on_rejected(self) -> str:
        """被组合层或风控拒绝 → 回到 IDLE。"""
        return self.move(IDLE)

    def on_closed(self) -> str:
        return self.move(COOLDOWN)

    def on_cooldown_end(self) -> str:
        return self.move(IDLE)

    def reset(self) -> str:
        self.state = GATED
        return self.state


class StrategyContext(Protocol):
    """只读上下文（设计 §2.6）：复权 K 线、指标、日线方向、持仓、交易池与期限结构。"""

    trading_day: int

    def bars(self, product: str, period: str, n: int) -> pd.DataFrame: ...

    def atr(self, product: str, period: str, n: int = 20) -> float: ...

    def regime(self, product: str, theta: float) -> str | None: ...

    def adx_d(self, product: str) -> float: ...

    def vol_ratio(self, product: str, period: str) -> float: ...

    def contract_series(self, contract: str, period: str, n: int) -> pd.DataFrame: ...

    def price_tick(self, product: str) -> float: ...

    def position(self, strategy: str, product: str) -> PositionState | None: ...

    def term(self, product: str) -> float | None: ...

    def active_products(self) -> list[str]:
        """当日 ACTIVE 品种（交易池，前一交易日日终结果）。"""
        ...

    def risk_atr(self, product: str, period: str) -> float:
        """风险标尺 ATR(period,20)，period ∈ {"1h","h4"}。"""
        ...

    def warmed(self, product: str) -> bool:
        """该品种全部所需指标已有效（05 §7.1 预热与样本边界）。"""
        ...


class Strategy(ABC):
    """策略接口（设计 §5.1）：不直接下单、不读写账户。"""

    name: str = "?"
    params: Mapping[str, Any] = {}

    def __init__(self, cfg: Config, scale: str) -> None:
        self._cfg = cfg
        self.scale = scale
        block = cfg.strategies.strategies.get(self.name)
        params = {} if block is None else dict(block.params.get(scale, {}))
        self.params = params
        self.machine = SignalMachine()
        # 设计 §4.6：风险标尺周期在开仓时确定，持仓期间不变；策略作用于全部 ACTIVE 品种（C3a）。
        self.risk_period = "1h" if block is None else block.risk_period

    @abstractmethod
    def warmup_bars(self) -> dict[str, int]:
        """各周期预热根数，如 `{"1h": 300, "1d": 120}`。"""

    @abstractmethod
    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        """已结算 K 线到达时返回信号列表（设计 §5.1 收盘决策）。"""

    def on_day_end(self, ctx: StrategyContext, trading_day: int) -> None:
        """日终计算（设计 §5.1：E 排名、I 展期判定）：默认无操作。"""

    def on_position_closed(self, pos: PositionState) -> None:
        """持仓平仓后的钩子（默认进入 COOLDOWN）。"""

    def warmed_entry_allowed(self, ctx: StrategyContext, product: str) -> bool:
        """ENTRY 前置（设计 §5.1、§7.1）：品种必须已完成预热。

        交易池的 `ACTIVE` 状态由 `RiskEngine` 规则 2 在每个开仓意图上把关，`WATCH` 品种的
        信号按 §5.1 写入影子账本，因此策略不重复按 ACTIVE 过滤。
        """
        check = getattr(ctx, "warmed", None)
        return True if check is None else bool(check(product))

    def entry_stop_raw(self, ref_price: float, direction: int, atr: float) -> float:
        """未给出其它依据时的原始止损 `ref ∓ initial_atr_mult × ATR_r`（设计 §4.6）。"""
        mult = float(self._cfg.settings.stops.initial_atr_mult)
        return float(ref_price) - int(direction) * mult * float(atr)

    def set_scale(self, scale: str) -> str:
        """尺度切换（设计 §5.14）：只替换参数，不重置信号状态机与策略内部状态。"""
        block = self._cfg.strategies.strategies.get(self.name)
        if block is not None and scale in block.params:
            self.params = dict(block.params[scale])
            self.scale = scale
        return self.scale

    def snapshot(self) -> dict:
        return {"state": self.machine.state, "scale": self.scale}

    def restore(self, data: dict) -> None:
        state = data.get("state")
        if state in STATES:
            self.machine.state = state
        self.scale = str(data.get("scale", self.scale))


def size_stop_dist(ref_price: float, stop_raw: float | None, atr: float, price_tick: float, cfg: Config) -> float:
    """策略只给 `stop_raw`，距离约束与取整统一由 §4.6 执行。"""
    return clip_stop_distance(ref_price, stop_raw, atr, price_tick, cfg.settings.stops)


def entry_signal(
    *,
    strategy: str,
    scale: str,
    product: str,
    period: str,
    direction: int,
    bar_datetime: int,
    ref_price: float,
    atr: float,
    stop_price: float,
    risk_period: str = "1h",
    ladder_step: float | None = None,
    score: float = 0.0,
    reason: str = "",
) -> Signal:
    """构造 ENTRY 信号，`signal_id` 按 §2.6 口径生成。

    `risk_period` 必须由策略传入其配置的风险标尺周期（设计 §4.6）；`ladder_step` 仅策略 G。
    """
    stop_dist = abs(float(ref_price) - float(stop_price))
    return Signal(
        signal_id=f"{strategy}:{product}:{bar_datetime}:{direction}:{ENTRY}",
        strategy=strategy,
        scale=scale,
        product=product,
        period=period,
        kind=ENTRY,
        direction=int(direction),
        bar_datetime=int(bar_datetime),
        ref_price=float(ref_price),
        atr=float(atr),
        risk_period=risk_period,
        stop_price=float(stop_price),
        stop_dist=stop_dist,
        ladder_step=ladder_step,
        score=float(score),
        reason=reason,
    )


def exit_signal(
    *,
    strategy: str,
    scale: str,
    product: str,
    period: str,
    direction: int,
    bar_datetime: int,
    ref_price: float,
    atr: float,
    risk_period: str = "1h",
    score: float = 0.0,
    reason: str = "",
) -> Signal:
    """构造 EXIT 信号（`direction` 为被平持仓方向）。"""
    return Signal(
        signal_id=f"{strategy}:{product}:{bar_datetime}:{direction}:{EXIT}",
        strategy=strategy,
        scale=scale,
        product=product,
        period=period,
        kind=EXIT,
        direction=int(direction),
        bar_datetime=int(bar_datetime),
        ref_price=float(ref_price),
        atr=float(atr),
        risk_period=risk_period,
        stop_price=None,
        stop_dist=None,
        ladder_step=None,
        score=float(score),
        reason=reason,
    )

