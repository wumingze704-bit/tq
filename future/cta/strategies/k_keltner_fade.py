"""策略 K：肯特纳假突破反向（设计 §5.10）。

- 环境闸门：`env = flat` 要求 `Regime(θ = 0.4) = FLAT` 且 `ADX_d < adx_max`；
  `flat_or_with_trend` 另允许顺日线方向（多头 `UP`、空头 `DOWN`）收割逆向假突破。
- Keltner：`mid = EMA(kc_len)`，`up/dn = mid ± k × ATR(1H,20)`。
- 假突破：`[t − W + 1 … t]` 内存在一根 j 使 `low[j] < dn[j]` 且 `low[j] < min(low[j−N … j−1])`
  → `ARMED`（记录 `prior_low`、`ext`）；`close > dn` 且 `close > prior_low` → `TRIGGERED`。
- 原始止损 `ext − stop_buffer_atr × ATR_r`；止盈 `high ≥ mid` 或浮盈 ≥ `tp_r` R。
- 平今规避按 §4.6：策略退出当日开仓时延后到下一交易日首根 1H。
- 风险标尺 1H（配置 `risk_period = "1h"`）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from cta.config import Config
from cta.indicators import keltner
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

#: 预热根数（设计 §5.10：N ≤ 30、W ≤ 3、Keltner 20 + ATR 20；日线 ADX14 + EMA60）。
WARMUP_1H = 300
WARMUP_1D = 120


def _tail(series) -> float:
    """已结算窗格的最后一个值（规则页 R10：策略源码不得出现 pandas 尾索引写法）。"""
    return float(np.asarray(series, dtype=float)[-1])


@dataclass
class _ProductState:
    """单品种状态：假突破极值与待执行退出。"""

    machine: SignalMachine = field(default_factory=SignalMachine)
    side: int = 0
    bar_seq: int = 0
    armed_seq: int = -1
    prior: float = math.nan      # prior_low（多）/ prior_high（空）
    ext: float = math.nan        # 假突破以来最低 low / 最高 high
    pending_exit_day: int = 0
    emitted_day: int = 0


class KeltnerFadeStrategy(Strategy):
    """肯特纳假突破反向（设计 §5.10）。"""

    name = "K"

    def __init__(self, cfg: Config, scale: str) -> None:
        super().__init__(cfg, scale)
        block = cfg.strategies.strategies.get(self.name)
        options = {} if block is None else dict(block.options)
        self.kc_len = int(options.get("kc_len", 20))
        self.theta = float(options.get("theta", 0.4))
        self.stop_buffer_atr = float(options.get("stop_buffer_atr", 0.25))
        self.tp_r = float(options.get("tp_r", 1.2))
        self.adx_exit_add = float(options.get("adx_exit_add", 5))
        self._states: dict[str, _ProductState] = {}

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": WARMUP_1H, "1d": WARMUP_1D}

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

        params = self.params
        closes = frame["close"].astype(float)
        upper, middle, lower = keltner(
            frame["high"], frame["low"], closes, self.kc_len, 20, float(params["k"])
        )
        mid = _tail(middle)
        dn = _tail(lower)
        up = _tail(upper)
        atr = float(ctx.atr(bar.product, "1h"))
        adx_d = float(ctx.adx_d(bar.product))
        regime = ctx.regime(bar.product, self.theta)
        label = "" if regime is None else str(regime)
        adx_max = float(params["adx_max"])
        if not (math.isfinite(atr) and atr > 0.0):
            return []
        close, open_price = float(bar.close), float(bar.open)
        low, high = float(bar.low), float(bar.high)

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
                return [self._exit(bar, pos, atr, "K_PENDING_EXIT")]
            # 环境退出：ADX 过热或 Regime 转为与持仓方向相反（设计 §5.10 第 7 条）
            opposite = (pos.direction > 0 and label == "DOWN") or (
                pos.direction < 0 and label == "UP"
            )
            overheated = math.isfinite(adx_d) and adx_d > adx_max + self.adx_exit_add
            if opposite or overheated:
                return self._strategy_exit(bar, pos, ctx, atr, "K_ENV_EXIT")
            if math.isfinite(mid):
                if pos.direction > 0:
                    take = high >= mid or (close - float(pos.entry_price)) / float(pos.r_price) >= self.tp_r
                else:
                    take = low <= mid or (float(pos.entry_price) - close) / float(pos.r_price) >= self.tp_r
                if take:
                    return self._strategy_exit(bar, pos, ctx, atr, "K_TAKE_PROFIT")
            return []
        if machine.state == IN_POSITION:
            machine.on_closed()
        elif machine.state == TRIGGERED:
            machine.on_rejected()

        if not self.warmed_entry_allowed(ctx, bar.product):
            machine.on_context(False)
            state.side = 0
            return []

        flat_ok = label == "FLAT" and math.isfinite(adx_d) and adx_d < adx_max
        with_trend = str(params["env"]) == "flat_or_with_trend"
        allow_long = flat_ok or (with_trend and label == "UP")
        allow_short = flat_ok or (with_trend and label == "DOWN")
        machine.on_context(bool(allow_long or allow_short))
        if machine.state == GATED:
            state.side = 0
            return []
        if machine.state == COOLDOWN:
            machine.on_cooldown_end()

        lows = np.asarray(frame["low"], dtype=float)
        highs = np.asarray(frame["high"], dtype=float)
        dn_values = np.asarray(lower, dtype=float)
        up_values = np.asarray(upper, dtype=float)
        window = int(params["W"])
        lookback = int(params["N"])
        if machine.state == IDLE:
            picked = 0
            prior = math.nan
            if allow_long:
                found = self._fake_break(lows, dn_values, lookback, window, side=1)
                if found is not None:
                    picked, prior = 1, found
            if picked == 0 and allow_short:
                found = self._fake_break(highs, up_values, lookback, window, side=-1)
                if found is not None:
                    picked, prior = -1, found
            if picked == 0:
                return []
            state.side = picked
            state.armed_seq = state.bar_seq
            state.prior = float(prior)
            state.ext = low if picked > 0 else high
            machine.arm()
        if machine.state != ARMED or state.side not in (1, -1):
            return []


        side = int(state.side)
        elapsed = int(state.bar_seq) - int(state.armed_seq)
        state.ext = min(state.ext, low) if side > 0 else max(state.ext, high)
        if side > 0:
            triggered = math.isfinite(dn) and close > dn and close > state.prior
        else:
            triggered = math.isfinite(up) and close < up and close < state.prior
        if not triggered:
            if elapsed >= window:
                machine.disarm()           # W 根内未收回 → IDLE（设计 §5.10 第 4 条）
                state.side = 0
            return []

        risk_atr = float(ctx.risk_atr(bar.product, self.risk_period))
        tick = ctx.price_tick(bar.product)
        if not (math.isfinite(risk_atr) and risk_atr > 0.0 and math.isfinite(tick) and tick > 0.0):
            return []
        stop_raw = (
            state.ext - self.stop_buffer_atr * risk_atr
            if side > 0
            else state.ext + self.stop_buffer_atr * risk_atr
        )
        stop_dist = size_stop_dist(close, stop_raw, risk_atr, tick, self._cfg)
        stop_price = close - side * stop_dist
        if side > 0:
            first = (mid - close) / (mid - dn) if math.isfinite(mid) and mid > dn else 0.0
            second = (state.prior - state.ext) / atr
        else:
            first = (close - mid) / (up - mid) if math.isfinite(mid) and up > mid else 0.0
            second = (state.ext - state.prior) / atr
        score = 0.5 * min(1.0, max(0.0, first)) + 0.5 * min(1.0, max(0.0, second))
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
                atr=risk_atr,
                risk_period=self.risk_period,
                stop_price=float(stop_price),
                score=float(score),
                reason="K_FADE_LONG" if side > 0 else "K_FADE_SHORT",
            )
        ]

    # -- 口径辅助 -------------------------------------------------------------
    @staticmethod
    def _fake_break(prices: np.ndarray, band: np.ndarray, lookback: int, window: int, *, side: int):
        """最近 `window` 根内的假突破：返回 prior_low / prior_high（设计 §5.10 第 3 条）。"""
        size = prices.size
        start = max(lookback + 1, size - int(window))
        for index in range(size - 1, start - 1, -1):
            if index - lookback < 0 or not math.isfinite(float(band[index])):
                continue
            prior_slice = prices[index - lookback : index]
            if prior_slice.size == 0:
                continue
            if side > 0:
                prior = float(np.min(prior_slice))
                if prices[index] < band[index] and prices[index] < prior:
                    return prior
            else:
                prior = float(np.max(prior_slice))
                if prices[index] > band[index] and prices[index] > prior:
                    return prior
        return None

    def _strategy_exit(self, bar: Bar, pos: PositionState, ctx: StrategyContext, atr: float, reason: str):
        """策略退出；当日开仓按 §4.6 平今规避延后到下一交易日首根 1H。"""
        if int(pos.entry_trading_day) == int(bar.trading_day):
            self._state(bar.product).pending_exit_day = int(ctx.next_trading_day())
            return []
        return [self._exit(bar, pos, atr, reason)]

    def _exit(self, bar: Bar, pos: PositionState, atr: float, reason: str) -> Signal:
        return exit_signal(
            strategy=self.name,
            scale=self.scale,
            product=bar.product,
            period="1h",
            direction=int(pos.direction),
            bar_datetime=int(bar.datetime),
            ref_price=float(bar.close),
            atr=float(atr),
            risk_period=self.risk_period,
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
                "prior": float(item.prior),
                "ext": float(item.ext),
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
            state.side = int(item.get("side", 0) or 0)
            state.bar_seq = int(item.get("bar_seq", 0) or 0)
            state.armed_seq = int(item.get("armed_seq", -1) or -1)
            state.prior = float(item.get("prior", math.nan) or math.nan)
            state.ext = float(item.get("ext", math.nan) or math.nan)
            state.pending_exit_day = int(item.get("pending_exit_day", 0) or 0)
            state.emitted_day = int(item.get("emitted_day", 0) or 0)

    def _state(self, product: str) -> _ProductState:
        key = str(product)
        if key not in self._states:
            self._states[key] = _ProductState()
        return self._states[key]


#: `backtest.run` 约定：模块导出 `Strategy`。
Strategy = KeltnerFadeStrategy

