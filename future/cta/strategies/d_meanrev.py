"""策略 D：震荡区间均值回归（设计 §5.6）。

- 环境闸门：`Regime(θ = 0.4) == FLAT` 且 `ADX_d(14) < adx_max`，与趋势策略严格互补。
- 超卖/超买后用「回到布林带内」确认（`ARMED` 后 `t+1 … t+3`），止盈用中轨或 1.2R；止损由统一状态机管理。
- 平今规避：止盈与入场同一交易日时延后到下一交易日首根 1H 结算执行（止损不延后）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from cta.config import Config
from cta.indicators import bollinger, rsi
from cta.models import Bar, PositionState, Signal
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
    """单品种状态：状态机与 ARMED 记录。"""

    machine: SignalMachine = field(default_factory=SignalMachine)
    side: int = 0
    bar_seq: int = 0          # 该品种已处理的 K 线序号（用于统计 ARMED 后经过的根数）
    armed_seq: int = -1       # 进入 ARMED 时的 bar_seq
    extreme: float = math.nan


class MeanRevStrategy(Strategy):
    """震荡区间均值回归（设计 §5.6）。"""

    name = "D"

    def __init__(self, cfg: Config, scale: str) -> None:
        super().__init__(cfg, scale)
        block = cfg.strategies.strategies.get(self.name)
        options = {} if block is None else dict(block.options)
        self.boll_len = int(options.get("boll_len", 20))
        self.rsi_len = int(options.get("rsi_len", 14))
        self.theta = float(options.get("theta", 0.4))
        self.trigger_bars = int(options.get("trigger_bars", 3))
        self.stop_buffer_atr = float(options.get("stop_buffer_atr", 0.25))
        self.tp_r = float(options.get("tp_r", 1.2))
        self.adx_exit_add = float(options.get("adx_exit_add", 5))
        self._states: dict[str, _ProductState] = {}

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": WARMUP_1H, "1d": 120}

    # -- 主逻辑 ---------------------------------------------------------------
    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        state = self._state(bar.product)
        state.bar_seq += 1
        machine = state.machine
        frame = ctx.bars(bar.product, "1h", WARMUP_1H)
        if frame is None or frame.empty:
            return []
        if int(np.asarray(frame["datetime"], dtype="int64")[-1]) != int(bar.datetime):
            return []
        if len(frame) < self.boll_len + 2:
            return []
        sigma = float(self.params["sigma"])
        upper_s, mid_s, lower_s = bollinger(frame["close"].astype(float), self.boll_len, sigma)
        upper, mid, lower = _tail(upper_s), _tail(mid_s), _tail(lower_s)
        if not all(math.isfinite(value) for value in (upper, mid, lower)):
            return []
        rsi_value = _tail(rsi(frame["close"].astype(float), self.rsi_len))
        if not math.isfinite(rsi_value):
            return []
        atr = float(ctx.atr(bar.product, "1h"))
        if not (math.isfinite(atr) and atr > 0.0):
            return []
        adx_d = float(ctx.adx_d(bar.product))
        adx_max = float(self.params["adx_max"])
        regime = ctx.regime(bar.product, self.theta)
        label = "" if regime is None else str(regime)
        close, low, high = float(bar.close), float(bar.low), float(bar.high)

        pos = ctx.position(self.name, bar.product)
        if pos is not None:
            if machine.can(IN_POSITION):
                machine.on_accepted()
            if label in ("UP", "DOWN") or (math.isfinite(adx_d) and adx_d > adx_max + self.adx_exit_add):
                return [self._exit(bar, pos, atr, "D_ENV_EXIT")]
            if pos.direction > 0:
                take = high >= mid or (close - float(pos.entry_price)) / float(pos.r_price) >= self.tp_r
            else:
                take = low <= mid or (float(pos.entry_price) - close) / float(pos.r_price) >= self.tp_r
            if not take:
                return []
            if int(pos.entry_trading_day) == int(bar.trading_day):
                return []                     # 平今规避：延后到下一交易日首根（设计 §5.6 第 7 条）
            return [self._exit(bar, pos, atr, "D_TAKE_PROFIT")]
        if machine.state == IN_POSITION:
            machine.on_closed()
        elif machine.state == TRIGGERED:
            machine.on_rejected()

        if not self.warmed_entry_allowed(ctx, bar.product):
            machine.on_context(False)
            state.side = 0
            return []

        gate = label == "FLAT" and math.isfinite(adx_d) and adx_d < adx_max
        machine.on_context(bool(gate))
        if machine.state == GATED:
            state.side = 0
            return []
        if machine.state == COOLDOWN:
            state.side = 0
            machine.on_cooldown_end()

        index = len(frame) - 1
        if machine.state == IDLE:
            if close < lower and rsi_value < float(self.params["rsi_long"]):
                side = 1
            elif close > upper and rsi_value > float(self.params["rsi_short"]):
                side = -1
            else:
                return []
            state.side = side
            state.armed_seq = state.bar_seq
            state.extreme = low if side > 0 else high
            machine.arm()
            return []
        if machine.state != ARMED or state.side not in (1, -1):
            return []

        side = state.side
        state.extreme = min(state.extreme, low) if side > 0 else max(state.extreme, high)
        elapsed = state.bar_seq - state.armed_seq
        if elapsed > self.trigger_bars:
            machine.disarm()
            state.side = 0
            return []
        if elapsed < 1:
            return []
        back_inside = close > lower if side > 0 else close < upper
        if not back_inside:
            return []

        tick = ctx.price_tick(bar.product)
        if not (math.isfinite(tick) and tick > 0.0):
            return []
        if side > 0:
            stop_raw = state.extreme - self.stop_buffer_atr * atr
            score = (mid - close) / (mid - lower) if mid > lower else 0.0
        else:
            stop_raw = state.extreme + self.stop_buffer_atr * atr
            score = (close - mid) / (upper - mid) if upper > mid else 0.0
        stop_dist = size_stop_dist(close, stop_raw, atr, tick, self._cfg)
        stop_price = close - side * stop_dist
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
                score=float(min(1.0, max(0.0, score))),
                reason="D_MEANREV_LONG" if side > 0 else "D_MEANREV_SHORT",
            )
        ]

    def _exit(self, bar: Bar, pos, atr: float, reason: str) -> Signal:
        return exit_signal(
            strategy=self.name,
            scale=self.scale,
            product=bar.product,
            period="1h",
            direction=int(pos.direction),
            bar_datetime=int(bar.datetime),
            ref_price=float(bar.close),
            atr=atr,
            score=0.0,
            reason=reason,
        )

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
                "bar_seq": int(item.bar_seq),
                "armed_seq": int(item.armed_seq),
                "extreme": float(item.extreme),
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
            state.bar_seq = int(item.get("bar_seq", 0) or 0)
            state.armed_seq = int(item.get("armed_seq", -1) or -1)
            state.extreme = float(item.get("extreme", math.nan) or math.nan)

    def _state(self, product: str) -> _ProductState:
        key = str(product)
        if key not in self._states:
            self._states[key] = _ProductState()
        return self._states[key]


#: `backtest.run` 约定：模块导出 `Strategy`。
Strategy = MeanRevStrategy



