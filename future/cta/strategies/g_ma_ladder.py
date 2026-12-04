"""策略 G：双均线趋势过滤 + 阶梯动量跟踪（设计 §5.8）。

- 信号周期按尺度为 H4（保守）或 1H（正常/激进）；EMA、ATR、动量都在信号周期上计算。
- 均线结构 `EMA_f > EMA_s` 且慢线向上；最近 `cross_window` 根内的金叉进入 `ARMED`，
  动量确认 `(close[t] − close[t−f]) / ATR ≥ m` 且 `close > EMA_f` 时触发。
- 原始止损 `min(low[t_x … t]) − stop_buffer_atr × ATR_r`；`ladder_step = step × ATR_r`
  写入 ENTRY，持仓期阶梯止损由 StopManager 计算（设计 §4.6）。
- 退出：`EMA_f` 下穿 `EMA_s` 后发出 `EXIT`；当日开仓的按 §4.6 平今规避延后。
- 风险标尺 H4（配置 `risk_period = "h4"`）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from cta.config import Config
from cta.indicators import ema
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

#: 预热根数（设计 §5.8：s ≤ 60、f ≤ 20、cross_window ≤ 6、日线 EMA60 + 斜率 5。
WARMUP_1H = 300
WARMUP_H4 = 200


def _tail(series) -> float:
    """已结算窗格的最后一个值（规则页 R10：策略源码不得出现 pandas 尾索引写法）。"""
    return float(np.asarray(series, dtype=float)[-1])


@dataclass
class _ProductState:
    """单品种状态：状态机、交叉事件与待执行退出。"""

    machine: SignalMachine = field(default_factory=SignalMachine)
    side: int = 0                 # ARMEd 方向：+1 多 / −1 空 / 0 无
    cross_dt: int = 0             # 当前 ARMED 使用的交叉 K 线 datetime
    last_cross: int = 0           # 已触发过的交叉 K 线 datetime（冷却用）
    extreme: float = math.nan     # 交叉以来最低 low（多）/最高 high（空）
    pending_exit_day: int = 0
    emitted_day: int = 0


class MaLadderStrategy(Strategy):
    """双均线趋势过滤 + 阶梯动量跟踪（设计 §5.8）。"""

    name = "G"

    def __init__(self, cfg: Config, scale: str) -> None:
        super().__init__(cfg, scale)
        block = cfg.strategies.strategies.get(self.name)
        options = {} if block is None else dict(block.options)
        self.ema_slope_lookback = int(options.get("ema_slope_lookback", 5))
        self.stop_buffer_atr = float(options.get("stop_buffer_atr", 0.25))
        self._states: dict[str, _ProductState] = {}

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": WARMUP_1H, "h4": WARMUP_H4, "1d": 120}

    # -- 主逻辑 ---------------------------------------------------------------
    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        state = self._state(bar.product)
        machine = state.machine
        params = self.params
        period = str(params.get("period", "1h"))
        frame = ctx.bars(bar.product, period, max(WARMUP_1H, WARMUP_H4))
        if frame is None or frame.empty or not self._settled(frame, period, bar):
            return []
        fast_len = int(params["f"])
        slow_len = int(params["s"])
        if len(frame) < max(slow_len, fast_len + self.ema_slope_lookback) + 2:
            machine.on_context(False)
            return []

        closes = frame["close"].astype(float)
        ema_fast = ema(closes, fast_len)
        ema_slow = ema(closes, slow_len)
        fast = _tail(ema_fast)
        slow = _tail(ema_slow)
        slow_prev = float(np.asarray(ema_slow, dtype=float)[-1 - self.ema_slope_lookback])
        atr_signal = _tail(frame["atr"]) if "atr" in frame else math.nan
        risk_atr = float(ctx.risk_atr(bar.product, self.risk_period))
        tick = ctx.price_tick(bar.product)
        if not all(
            math.isfinite(value) and value > 0.0
            for value in (fast, slow, atr_signal, risk_atr, tick)
        ):
            return []

        theta = float(params["theta"])
        regime = ctx.regime(bar.product, theta)
        label = "" if regime is None else str(regime)
        allow_long, allow_short = self._direction_allowed(params.get("regime", "off"), label)
        close = float(bar.close)

        pos = ctx.position(self.name, bar.product)
        if pos is not None:
            if machine.can(IN_POSITION):
                machine.on_accepted()
            crossed = fast < slow if pos.direction > 0 else fast > slow
            if not crossed:
                return []
            if int(pos.entry_trading_day) == int(bar.trading_day):
                state.pending_exit_day = int(ctx.next_trading_day())
                return []                     # 平今规避（设计 §4.6）
            return [self._exit(bar, pos, risk_atr, "G_CROSS_EXIT")]
        if machine.state == IN_POSITION:
            machine.on_closed()
        elif machine.state == TRIGGERED:
            machine.on_rejected()
        if state.pending_exit_day and int(bar.trading_day) >= int(state.pending_exit_day):
            state.pending_exit_day = 0
        if not self.warmed_entry_allowed(ctx, bar.product):
            machine.on_context(False)
            state.side = 0
            return []

        gate = (fast - slow) * (slow - slow_prev) > 0.0 and (allow_long or allow_short)
        machine.on_context(bool(gate))
        if machine.state == GATED:
            state.side = 0
            return []
        if machine.state == COOLDOWN:
            machine.on_cooldown_end()

        side = 1 if fast > slow else -1
        side_allowed = allow_long if side > 0 else allow_short
        if not side_allowed:
            if machine.state == ARMED:
                machine.disarm()
            state.side = 0
            return []


        window = int(params["cross_window"])
        cross = self._latest_cross(frame, ema_fast, ema_slow, window, side)
        if machine.state == IDLE:
            if cross is None or cross[1] == state.last_cross:
                return []
            index, cross_dt = cross
            state.side = side
            state.cross_dt = int(cross_dt)
            lows = np.asarray(frame["low"], dtype=float)
            highs = np.asarray(frame["high"], dtype=float)
            state.extreme = float(lows[index]) if side > 0 else float(highs[index])
            machine.arm()
        if machine.state != ARMED or state.side != side:
            return []

        lows = np.asarray(frame["low"], dtype=float)
        highs = np.asarray(frame["high"], dtype=float)
        stamps = np.asarray(frame["datetime"], dtype="int64")
        state.extreme = (
            min(state.extreme, float(lows[-1])) if side > 0 else max(state.extreme, float(highs[-1]))
        )
        cross_pos = [i for i, stamp in enumerate(stamps) if int(stamp) == int(state.cross_dt)]
        if not cross_pos:
            machine.disarm()
            state.side = 0
            return []
        if (len(stamps) - 1) - cross_pos[-1] >= window:
            machine.disarm()               # 超出 cross_window 未触发（设计 §5.8 第 3 条）
            state.side = 0
            return []
        if (side > 0 and fast < slow) or (side < 0 and fast > slow):
            machine.disarm()
            state.side = 0
            return []

        lookback = int(params["f"])
        mom = (close - float(np.asarray(closes, dtype=float)[-1 - lookback])) / atr_signal
        if side > 0:
            confirmed = mom >= float(params["m"]) and close > fast
        else:
            confirmed = mom <= -float(params["m"]) and close < fast
        if not confirmed:
            return []

        if side > 0:
            stop_raw = state.extreme - self.stop_buffer_atr * risk_atr
        else:
            stop_raw = state.extreme + self.stop_buffer_atr * risk_atr
        stop_dist = size_stop_dist(close, stop_raw, risk_atr, tick, self._cfg)
        stop_price = close - side * stop_dist
        slope = self._slope(ctx, bar)
        score = 0.0
        if math.isfinite(mom) and float(params["m"]) > 0.0:
            score += 0.5 * min(1.0, mom / (2.0 * float(params["m"])))
        if math.isfinite(slope):
            score += 0.5 * min(1.0, abs(slope) / (2.0 * 0.4))
        state.last_cross = int(state.cross_dt)
        machine.trigger()
        return [
            entry_signal(
                strategy=self.name,
                scale=self.scale,
                product=bar.product,
                period=period,
                direction=side,
                bar_datetime=int(bar.datetime),
                ref_price=close,
                atr=risk_atr,
                risk_period=self.risk_period,
                stop_price=float(stop_price),
                ladder_step=float(params["step"]) * risk_atr,
                score=float(min(1.0, max(0.0, score))),
                reason="G_MA_LADDER_UP" if side > 0 else "G_MA_LADDER_DOWN",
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
                "cross_dt": int(item.cross_dt),
                "last_cross": int(item.last_cross),
                "extreme": float(item.extreme),
                "pending_exit_day": int(item.pending_exit_day),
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
            state.cross_dt = int(item.get("cross_dt", 0) or 0)
            state.last_cross = int(item.get("last_cross", 0) or 0)
            state.extreme = float(item.get("extreme", math.nan) or math.nan)
            state.pending_exit_day = int(item.get("pending_exit_day", 0) or 0)

    def _state(self, product: str) -> _ProductState:
        key = str(product)
        if key not in self._states:
            self._states[key] = _ProductState()
        return self._states[key]

    # -- 口径辅助 -------------------------------------------------------------
    @staticmethod
    def _settled(frame: pd.DataFrame, period: str, bar: Bar) -> bool:
        """H4 只在时段线最后一根 1H 结算时评估；1H 要求末行即当前 K 线（规则页 K4）。"""
        if period == "1h":
            return int(np.asarray(frame["datetime"], dtype="int64")[-1]) == int(bar.datetime)
        if "available_from" not in frame:
            return False
        return int(np.asarray(frame["available_from"], dtype="int64")[-1]) == int(bar.datetime)

    @staticmethod
    def _latest_cross(frame: pd.DataFrame, fast: pd.Series, slow: pd.Series, window: int, side: int):
        """最近 `window` 根（含当前）内的交叉：(index, datetime)；无则 None（设计 §5.8 第 3 条）。"""
        fast_values = np.asarray(fast, dtype=float)
        slow_values = np.asarray(slow, dtype=float)
        stamps = np.asarray(frame["datetime"], dtype="int64")
        start = max(1, len(fast_values) - int(window))
        for index in range(len(fast_values) - 1, start - 1, -1):
            if side > 0:
                hit = fast_values[index] > slow_values[index] and fast_values[index - 1] <= slow_values[index - 1]
            else:
                hit = fast_values[index] < slow_values[index] and fast_values[index - 1] >= slow_values[index - 1]
            if hit:
                return index, int(stamps[index])
        return None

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

    def _exit(self, bar: Bar, pos: PositionState, atr: float, reason: str) -> Signal:
        return exit_signal(
            strategy=self.name,
            scale=self.scale,
            product=bar.product,
            period=str(self.params.get("period", "1h")),
            direction=int(pos.direction),
            bar_datetime=int(bar.datetime),
            ref_price=float(bar.close),
            atr=float(atr),
            risk_period=self.risk_period,
            score=0.0,
            reason=reason,
        )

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
Strategy = MaLadderStrategy

