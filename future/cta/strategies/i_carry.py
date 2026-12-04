"""策略 I：期限结构展期顺势（Carry，设计 §5.9）。

- 日终（`on_day_end`）读取 `ctx.term()`（前一交易日日终的 ry，由任务 1 的次主力与期限结构
  口径计算）：`ry ≥ θ_c` 连续 `confirm_days`（2）个交易日 → 多头候选，有效期 `entry_window`
  个交易日；空头对称（`ry ≤ −θ_c`）。
- 持仓退出：日终 `ry < θ_c × exit_ratio`（空头 `ry > −θ_c × exit_ratio`）或 Regime 转为与
  持仓方向相反 → 下一交易日首根 1H 结算发出 `EXIT`。
- 1H 择时：候选有效期内，`low ≤ EMA20_1h + pullback_upper_atr × ATR` 之后出现
  `close > EMA20_1h` 且 `close > open`（空头对称）→ `TRIGGERED`。
- 风险标尺 H4（配置 `risk_period = "h4"`）。F 对 I 恒不启用（`term_filter = "off"`）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from cta.config import Config
from cta.indicators import ema
from cta.models import Bar, PositionState, Signal
from cta.strategies.base import (
    COOLDOWN,
    GATED,
    IDLE,
    IN_POSITION,
    STATES,
    TRIGGERED,
    SignalMachine,
    Strategy,
    StrategyContext,
    entry_signal,
    exit_signal,
    size_stop_dist,
)

#: 预热根数（设计 §5.9：日线 EMA60 + 斜率 5 + ATR_d 20、确认 2 日；1H EMA20 择时）。
WARMUP_1H = 300
WARMUP_1D = 120


def _tail(series) -> float:
    """已结算窗格的最后一个值（规则页 R10：策略源码不得出现 pandas 尾索引写法）。"""
    return float(np.asarray(series, dtype=float)[-1])


@dataclass
class _ProductState:
    """单品种状态：连击计数、候选有效期、择时触碰与待执行退出。"""

    machine: SignalMachine = field(default_factory=SignalMachine)
    long_streak: int = 0
    short_streak: int = 0
    candidate: int = 0            # 0 / +1 / −1
    candidate_day: int = 0        # 候选产生日（交易日）
    days_left: int = 0            # 候选剩余有效期（交易日）
    touched: bool = False
    pending_exit_day: int = 0
    emitted_day: int = 0


class CarryStrategy(Strategy):
    """期限结构展期顺势（设计 §5.9）。"""

    name = "I"

    def __init__(self, cfg: Config, scale: str) -> None:
        super().__init__(cfg, scale)
        block = cfg.strategies.strategies.get(self.name)
        options = {} if block is None else dict(block.options)
        self.confirm_days = int(options.get("confirm_days", 2))
        self.ema_1h = int(options.get("ema_1h", 20))
        self.pullback_upper_atr = float(options.get("pullback_upper_atr", 0.3))
        self._states: dict[str, _ProductState] = {}

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": WARMUP_1H, "h4": 60, "1d": WARMUP_1D}

    # -- 日终判定（设计 §5.9 第 1 条） ----------------------------------------
    def on_day_end(self, ctx: StrategyContext, trading_day: int) -> None:
        theta_c = float(self.params["theta_c"])
        exit_ratio = float(self.params["exit_ratio"])
        window = int(self.params["entry_window"])
        theta = float(self.params["theta"])
        day = int(trading_day)
        next_day = int(ctx.next_trading_day())
        active = {str(product) for product in ctx.active_products()}
        for product in sorted(active | set(self._states)):
            state = self._state(product)
            if not self.warmed_entry_allowed(ctx, product):
                continue
            ry = ctx.term(product)
            pos = ctx.position(self.name, product)
            if pos is not None:
                # 策略退出：ry 跌破退出线，或 Regime 转为与持仓方向相反（设计 §5.9 第 5 条）。
                label = ctx.regime(product, theta)
                opposite = (pos.direction > 0 and label == "DOWN") or (
                    pos.direction < 0 and label == "UP"
                )
                weak = False
                if ry is not None:
                    weak = (
                        float(ry) < theta_c * exit_ratio
                        if pos.direction > 0
                        else float(ry) > -theta_c * exit_ratio
                    )
                if opposite or weak:
                    state.pending_exit_day = next_day
                continue
            if product not in active:
                continue
            if ry is None:
                state.long_streak = 0
                state.short_streak = 0
            else:
                state.long_streak = state.long_streak + 1 if float(ry) >= theta_c else 0
                state.short_streak = state.short_streak + 1 if float(ry) <= -theta_c else 0
            if state.long_streak >= self.confirm_days:
                state.candidate = 1
                state.candidate_day = day
                state.days_left = window
                state.touched = False
                state.long_streak = 0
            elif state.short_streak >= self.confirm_days:
                state.candidate = -1
                state.candidate_day = day
                state.days_left = window
                state.touched = False
                state.short_streak = 0
            elif state.candidate and day > int(state.candidate_day):
                state.days_left = int(state.days_left) - 1
                if state.days_left <= 0:
                    state.candidate = 0
                    state.touched = False


    # -- 1H 择时（设计 §5.9 第 3~4 条） ---------------------------------------
    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        state = self._state(bar.product)
        machine = state.machine
        frame = ctx.bars(bar.product, "1h", WARMUP_1H)
        if frame is None or frame.empty:
            return []
        if int(np.asarray(frame["datetime"], dtype="int64")[-1]) != int(bar.datetime):
            return []

        pos = ctx.position(self.name, bar.product)
        if pos is not None:
            if machine.can(IN_POSITION):
                machine.on_accepted()
            if (
                state.pending_exit_day
                and int(bar.trading_day) >= int(state.pending_exit_day)
                and int(state.emitted_day) != int(bar.trading_day)
            ):
                state.emitted_day = int(bar.trading_day)
                state.pending_exit_day = 0
                return [self._exit(bar, pos, ctx)]
            return []
        if machine.state == IN_POSITION:
            machine.on_closed()
        elif machine.state == TRIGGERED:
            machine.on_rejected()

        if not self.warmed_entry_allowed(ctx, bar.product):
            machine.on_context(False)
            return []

        candidate = int(state.candidate)
        if candidate == 0 or int(state.days_left) <= 0:
            machine.on_context(False)
            return []

        theta = float(self.params["theta"])
        regime = ctx.regime(bar.product, theta)
        label = "" if regime is None else str(regime)
        allow_long, allow_short = self._direction_allowed(self.params.get("regime", "off"), label)
        allowed = allow_long if candidate > 0 else allow_short
        machine.on_context(bool(allowed))
        if machine.state == GATED:
            return []
        if machine.state == COOLDOWN:
            machine.on_cooldown_end()
        if machine.state == IDLE:
            machine.arm()               # 候选有效 → ARMED（设计 §5.1 状态机）

        atr = float(ctx.atr(bar.product, "1h"))
        line = _tail(ema(frame["close"].astype(float), self.ema_1h))
        if not (math.isfinite(atr) and atr > 0.0 and math.isfinite(line)):
            return []
        close, open_price = float(bar.close), float(bar.open)
        low, high = float(bar.low), float(bar.high)
        if candidate > 0:
            if low <= line + self.pullback_upper_atr * atr:
                state.touched = True
            ready = state.touched and close > line and close > open_price
        else:
            if high >= line - self.pullback_upper_atr * atr:
                state.touched = True
            ready = state.touched and close < line and close < open_price
        if not ready:
            return []

        risk_atr = float(ctx.risk_atr(bar.product, self.risk_period))
        tick = ctx.price_tick(bar.product)
        if not (math.isfinite(risk_atr) and risk_atr > 0.0 and math.isfinite(tick) and tick > 0.0):
            return []
        stop_raw = self.entry_stop_raw(close, candidate, risk_atr)
        stop_dist = size_stop_dist(close, stop_raw, risk_atr, tick, self._cfg)
        stop_price = close - candidate * stop_dist
        theta_c = float(self.params["theta_c"])
        ry = ctx.term(bar.product)
        score = 0.0 if ry is None else min(1.0, abs(float(ry)) / (2.0 * theta_c))
        machine.trigger()
        state.candidate = 0
        state.days_left = 0
        state.touched = False
        return [
            entry_signal(
                strategy=self.name,
                scale=self.scale,
                product=bar.product,
                period="1h",
                direction=candidate,
                bar_datetime=int(bar.datetime),
                ref_price=close,
                atr=risk_atr,
                risk_period=self.risk_period,
                stop_price=float(stop_price),
                score=float(score),
                reason="I_CARRY_LONG" if candidate > 0 else "I_CARRY_SHORT",
            )
        ]

    def _exit(self, bar: Bar, pos: PositionState, ctx: StrategyContext) -> Signal:
        return exit_signal(
            strategy=self.name,
            scale=self.scale,
            product=bar.product,
            period="1h",
            direction=int(pos.direction),
            bar_datetime=int(bar.datetime),
            ref_price=float(bar.close),
            atr=float(ctx.risk_atr(bar.product, self.risk_period)),
            risk_period=self.risk_period,
            score=0.0,
            reason="I_CARRY_EXIT",
        )

    @staticmethod
    def _direction_allowed(mode: object, label: str) -> tuple[bool, bool]:
        """`regime` 参数口径（设计 §5.1）：same / not_against / off。"""
        text = str(mode)
        if text == "off":
            return True, True
        if label not in {"UP", "DOWN", "FLAT"}:
            return False, False
        if text == "same":
            return label == "UP", label == "DOWN"
        if text == "not_against":
            return label != "DOWN", label != "UP"
        return True, True


    # -- 钩子与状态 -----------------------------------------------------------
    def on_position_closed(self, pos: PositionState) -> None:
        state = self._state(pos.product)
        state.candidate = 0
        state.days_left = 0
        state.touched = False
        if state.machine.state == IN_POSITION:
            state.machine.on_closed()
        elif state.machine.state == TRIGGERED:
            state.machine.on_rejected()

    def snapshot(self) -> dict:
        data = super().snapshot()
        data["products"] = {
            product: {
                "state": item.machine.state,
                "long_streak": int(item.long_streak),
                "short_streak": int(item.short_streak),
                "candidate": int(item.candidate),
                "candidate_day": int(item.candidate_day),
                "days_left": int(item.days_left),
                "touched": bool(item.touched),
                "pending_exit_day": int(item.pending_exit_day),
                "emitted_day": int(item.emitted_day),
            }
            for product, item in self._states.items()
        }
        return data

    def restore(self, data: dict) -> None:
        super().restore(data)
        for product, item in dict(data.get("products") or {}).items():
            state = self._state(str(product))
            if item.get("state") in STATES:
                state.machine.state = str(item["state"])
            state.long_streak = int(item.get("long_streak", 0) or 0)
            state.short_streak = int(item.get("short_streak", 0) or 0)
            state.candidate = int(item.get("candidate", 0) or 0)
            state.candidate_day = int(item.get("candidate_day", 0) or 0)
            state.days_left = int(item.get("days_left", 0) or 0)
            state.touched = bool(item.get("touched", False))
            state.pending_exit_day = int(item.get("pending_exit_day", 0) or 0)
            state.emitted_day = int(item.get("emitted_day", 0) or 0)

    def _state(self, product: str) -> _ProductState:
        key = str(product)
        if key not in self._states:
            self._states[key] = _ProductState()
        return self._states[key]


#: `backtest.run` 约定：模块导出 `Strategy`。
Strategy = CarryStrategy

