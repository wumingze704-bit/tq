"""策略 B：多周期趋势共振与均线回调（设计 §5.4）。

- 日线闸门用 `Regime(θ)`（前一交易日日终结果，`ctx.regime`）；只在 `UP`/`DOWN` 中运行。
- 1H 趋势 `EMA20 > EMA60`（空头反向），回踩 `EMA20`（或 BOLL 中轨，按 `ref` 参数）进入 `ARMED`，
  随后 `W` 根内出现企稳确认（收盘重回 EMA20 之上、收阳，可选突破前高）触发。
- 每段日线趋势最多入场 `max_entries` 次；Regime 变化时计数清零。
- 策略只给 `stop_raw`（ARMED 以来极值 ± `stop_buffer_atr × ATR`），距离约束与取整由 `size_stop_dist` 执行。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from cta.config import Config
from cta.indicators import bollinger, ema
from cta.models import Bar, PositionState, Signal
from cta.regime import slope_series
from cta.strategies.base import (
    ARMED,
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

WARMUP_1H = 300


def _tail(series) -> float:
    """已结算窗格的最后一个值（规则页 R10：策略源码不得出现 pandas 尾索引写法）。"""
    return float(np.asarray(series, dtype=float)[-1])


@dataclass
class _ProductState:
    """单品种状态：状态机、ARMED 记录、每段趋势入场计数。"""

    machine: SignalMachine = field(default_factory=SignalMachine)
    side: int = 0                 # ARMED 方向：+1 多 / −1 空 / 0 无
    armed_index: int = -1         # ARMED 所在 1H 序号
    swing: float = math.nan       # ARMED 前 swing_lookback 根的最高 high（多）/最低 low（空）
    extreme: float = math.nan     # ARMED 以来最低 low（多）/最高 high（空）
    trend: str = ""               # 当前计数的日线趋势（UP / DOWN）
    entries: int = 0              # 该段趋势已入场次数


class PullbackStrategy(Strategy):
    """趋势回调策略（设计 §5.4）。"""

    name = "B"

    def __init__(self, cfg: Config, scale: str) -> None:
        super().__init__(cfg, scale)
        block = cfg.strategies.strategies.get(self.name)
        options = {} if block is None else dict(block.options)
        self.ema_fast = int(options.get("ema_fast", 20))
        self.ema_slow = int(options.get("ema_slow", 60))
        self.boll_len = int(options.get("boll_len", 20))
        self.boll_k = float(options.get("boll_k", 2.0))
        self.pullback_upper_atr = float(options.get("pullback_upper_atr", 0.3))
        self.invalid_pullback_atr = float(options.get("invalid_pullback_atr", 2.0))
        self.swing_lookback = int(options.get("swing_lookback", 20))
        self.stop_buffer_atr = float(options.get("stop_buffer_atr", 0.25))
        self._states: dict[str, _ProductState] = {}

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": WARMUP_1H, "1d": 120}

    # -- 主逻辑 ---------------------------------------------------------------
    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        state = self._state(bar.product)
        machine = state.machine
        frame = ctx.bars(bar.product, "1h", WARMUP_1H)
        if frame is None or frame.empty:
            return []
        if int(np.asarray(frame["datetime"], dtype="int64")[-1]) != int(bar.datetime):
            return []
        if len(frame) < max(self.ema_slow, self.swing_lookback) + 2:
            return []

        closes = frame["close"].astype(float)
        ema_fast = ema(closes, self.ema_fast)
        ema_slow = ema(closes, self.ema_slow)
        boll_mid = bollinger(closes, self.boll_len, self.boll_k)[1]
        atr = float(ctx.atr(bar.product, "1h"))
        if not (math.isfinite(atr) and atr > 0.0):
            return []
        fast = _tail(ema_fast)
        slow = _tail(ema_slow)
        mid_band = _tail(boll_mid)
        close = float(bar.close)
        theta = float(self.params["theta"])
        regime = ctx.regime(bar.product, theta)
        label = "" if regime is None else str(regime)

        pos = ctx.position(self.name, bar.product)
        if pos is not None:
            if machine.can(IN_POSITION):
                machine.on_accepted()
            keep = (pos.direction > 0 and label == "UP") or (pos.direction < 0 and label == "DOWN")
            if keep:
                return []
            return [
                exit_signal(
                    strategy=self.name,
                    scale=self.scale,
                    product=bar.product,
                    period="1h",
                    direction=int(pos.direction),
                    bar_datetime=int(bar.datetime),
                    ref_price=close,
                    atr=atr,
                    score=0.0,
                    reason="B_REGIME_EXIT",
                )
            ]
        if machine.state == IN_POSITION:
            machine.on_closed()
        elif machine.state == TRIGGERED:
            machine.on_rejected()

        if not self.warmed_entry_allowed(ctx, bar.product):
            machine.on_context(False)
            state.side = 0
            return []

        if state.trend != label:
            # 设计 §5.4 第 6 条：Regime 由 UP（或 DOWN）变为非该方向时入场计数清零；
            # 清零必须发生在 GATED 早退之前，否则经 FLAT 中断后计数不会重置。
            state.trend = label
            state.entries = 0

        aligned = (label == "UP" and fast > slow) or (label == "DOWN" and fast < slow)
        machine.on_context(bool(aligned))
        if machine.state == GATED:
            state.side = 0
            return []
        if machine.state == COOLDOWN:
            state.side = 0
            machine.on_cooldown_end()

        side = 1 if label == "UP" else -1
        if state.entries >= int(self.params["max_entries"]):
            return []

        p_atr = float(self.params["p_atr"])
        lines = [fast] if str(self.params.get("ref", "ema20")) == "ema20" else [fast, mid_band]
        low = float(bar.low)
        high = float(bar.high)
        if side > 0:
            touched = any(
                low <= line + self.pullback_upper_atr * atr and low >= line - p_atr * atr
                for line in lines
            )
        else:
            touched = any(
                high >= line - self.pullback_upper_atr * atr and high <= line + p_atr * atr
                for line in lines
            )
        index = len(frame) - 1
        if machine.state == IDLE:
            if not touched:
                return []
            window = frame.iloc[max(0, index - self.swing_lookback) : index]
            if window.empty:
                return []
            swing = float(window["high"].max()) if side > 0 else float(window["low"].min())
            state.side = side
            state.armed_index = index
            state.swing = swing
            state.extreme = low if side > 0 else high
            machine.arm()
        if machine.state != ARMED or state.side != side:
            return []

        state.extreme = min(state.extreme, low) if side > 0 else max(state.extreme, high)
        broken = close < slow if side > 0 else close > slow
        too_deep = (
            state.swing - low > self.invalid_pullback_atr * atr
            if side > 0
            else high - state.swing > self.invalid_pullback_atr * atr
        )
        if broken or too_deep:
            machine.disarm()
            state.side = 0
            return []
        if index - state.armed_index + 1 > int(self.params["W"]):
            machine.disarm()
            state.side = 0
            return []

        if side > 0:
            confirmed = close > fast and close > float(bar.open)
        else:
            confirmed = close < fast and close < float(bar.open)
        if bool(self.params.get("break_prev_high", True)):
            previous_high = float(np.asarray(frame["high"], dtype=float)[-2])
            previous_low = float(np.asarray(frame["low"], dtype=float)[-2])
            confirmed = confirmed and (close > previous_high if side > 0 else close < previous_low)
        if not confirmed:
            return []

        tick = ctx.price_tick(bar.product)
        if not (math.isfinite(tick) and tick > 0.0):
            return []
        if side > 0:
            stop_raw = state.extreme - self.stop_buffer_atr * atr
        else:
            stop_raw = state.extreme + self.stop_buffer_atr * atr
        stop_dist = size_stop_dist(close, stop_raw, atr, tick, self._cfg)
        stop_price = close - side * stop_dist
        slope = self._slope(ctx, bar)
        score = min(1.0, abs(slope) / (2.0 * theta)) if math.isfinite(slope) else 0.0
        state.entries += 1
        machine.trigger()
        return [
            entry_signal(
                strategy=self.name,
                scale=self.scale,
                product=bar.product,
                period="1h",
                direction=side,
                bar_datetime=int(bar.datetime),
                ref_price=close,
                atr=atr,
                stop_price=float(stop_price),
                score=float(score),
                reason="B_PULLBACK_UP" if side > 0 else "B_PULLBACK_DOWN",
            )
        ]

    # -- 钩子与状态 -----------------------------------------------------------
    def on_position_closed(self, pos: PositionState) -> None:
        state = self._state(pos.product)
        state.side = 0
        if state.machine.state == IN_POSITION:
            state.machine.on_closed()
        elif state.machine.state == TRIGGERED:
            state.machine.on_rejected()

    def snapshot(self) -> dict:
        data = super().snapshot()
        data["products"] = {
            product: {
                "state": item.machine.state,
                "side": int(item.side),
                "armed_index": int(item.armed_index),
                "swing": float(item.swing),
                "extreme": float(item.extreme),
                "trend": item.trend,
                "entries": int(item.entries),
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
            state.side = int(item.get("side", 0) or 0)
            state.armed_index = int(item.get("armed_index", -1) or -1)
            state.swing = float(item.get("swing", math.nan) or math.nan)
            state.extreme = float(item.get("extreme", math.nan) or math.nan)
            state.trend = str(item.get("trend", "") or "")
            state.entries = int(item.get("entries", 0) or 0)

    def _state(self, product: str) -> _ProductState:
        key = str(product)
        if key not in self._states:
            self._states[key] = _ProductState()
        return self._states[key]

    def _slope(self, ctx: StrategyContext, bar: Bar) -> float:
        """日线斜率（设计 §5.2），只取当时已完成的日线，用于 score。"""
        daily = ctx.bars(bar.product, "1d", 120)
        if daily is None or daily.empty:
            return math.nan
        if "available_from" in daily.columns:
            daily = daily[daily["available_from"].astype("int64") < int(bar.datetime)]
        if len(daily) < 70:
            return math.nan
        return _tail(slope_series(daily["high"], daily["low"], daily["close"], self._cfg.settings.regime))


#: `backtest.run` 约定：模块导出 `Strategy`。
Strategy = PullbackStrategy

