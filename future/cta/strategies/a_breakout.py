"""策略 A：波动率自适应通道突破（设计 §5.3）。

- 信号周期由尺度参数 `period` 决定（保守 h4，正常/激进 1h）。引擎在每个 1H 结算时调用 `on_bar`，
  H4 尺度只在时段线最后一根 1H 结算时评估（该 H4 行的 `available_from == bar.datetime`）。
- 只使用已结算 K 线：通道窗口 `[t−N … t−1]`（`indicators.donchian` 内含 shift(1)），
  量能为槽位归一口径（1H 槽位 / H4 时段槽位，设计 §3.6、§5.1）。
- 策略只给原始止损 `stop_raw`；ATR 夹逼与跳取整由 `base.size_stop_dist`（设计 §4.6）执行。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from cta.clock import from_ns, h4_group
from cta.config import Config
from cta.indicators import donchian, sma
from cta.indicators import vol_ratio as slot_vol_ratio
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
    size_stop_dist,
)

#: 预热根数（设计 §5.3：通道 N ≤ 40、ATR 平滑 100）。
WARMUP_1H = 300
WARMUP_H4 = 200


def _last(series: pd.Series) -> float:
    """取已结算窗格的最后一根（规则页 R10 禁止策略源码出现前视写法，故不用 pandas 尾索引）。"""
    return float(np.asarray(series, dtype=float)[-1])


@dataclass
class _ProductState:
    """单品种状态（一策略多品种，设计 §5.1）：状态机 + 冷却复位信号。"""

    machine: SignalMachine = field(default_factory=SignalMachine)
    need_reset: int = 0          # 退出后要求 close < upper（+1）/ close > lower（−1）才能再武装


class BreakoutStrategy(Strategy):
    """波动率闸门 + 日线方向 + 通道突破 + 量能/持仓确认（设计 §5.3）。"""

    name = "A"

    def __init__(self, cfg: Config, scale: str) -> None:
        super().__init__(cfg, scale)
        block = cfg.strategies.strategies.get(self.name)
        options = {} if block is None else dict(block.options)
        self.atr_sma_len = int(options.get("atr_sma_len", 100))
        self.oi_lookback = int(options.get("oi_lookback", 3))
        self.oi_sma_len = int(options.get("oi_sma_len", 20))
        self._states: dict[str, _ProductState] = {}

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": WARMUP_1H, "h4": WARMUP_H4, "1d": 120}

    # -- 主逻辑 ---------------------------------------------------------------
    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        state = self._state(bar.product)
        machine = state.machine
        if ctx.position(self.name, bar.product) is not None:
            if machine.can(IN_POSITION):
                machine.on_accepted()
            return []                       # A 无额外退出，交由统一止损（设计 §5.3 第 7 条）
        if machine.state == IN_POSITION:
            machine.on_closed()             # 平仓后首根：进入 COOLDOWN
        elif machine.state == TRIGGERED:
            machine.on_rejected()           # 委托被风控或放弃

        if not self.warmed_entry_allowed(ctx, bar.product):
            machine.on_context(False)
            return []

        params = self.params
        period = str(params.get("period", "1h"))
        frame = ctx.bars(bar.product, period, max(WARMUP_1H, WARMUP_H4))
        if frame is None or frame.empty or not self._settled(frame, period, bar):
            return []
        n = int(params["N"])
        if len(frame) < max(n + 1, self.atr_sma_len):
            machine.on_context(False)
            return []
        atr = _last(frame["atr"]) if "atr" in frame else math.nan
        atr_ref = _last(sma(frame["atr"].astype(float), self.atr_sma_len))
        if not (math.isfinite(atr) and math.isfinite(atr_ref) and atr > 0.0 and atr_ref > 0.0):
            machine.on_context(False)
            return []

        close = _last(frame["close"])
        upper_s, lower_s, mid_s = donchian(frame["high"], frame["low"], n)
        upper = _last(upper_s)
        lower = _last(lower_s)
        mid = _last(mid_s)
        if not all(math.isfinite(value) for value in (upper, lower, mid)):
            machine.on_context(False)
            return []

        theta = float(params["theta"])
        regime = ctx.regime(bar.product, theta)
        label = "" if regime is None else str(regime)
        allow_long, allow_short = self._direction_allowed(params.get("regime", "off"), label)
        gate = atr >= float(params["k_atr"]) * atr_ref
        machine.on_context(bool(gate and (allow_long or allow_short)))
        if machine.state == GATED:
            return []

        if machine.state == COOLDOWN:
            reset = (
                state.need_reset == 0
                or (state.need_reset > 0 and close < upper)
                or (state.need_reset < 0 and close > lower)
            )
            if not reset:
                return []
            state.need_reset = 0
            machine.on_cooldown_end()

        broke_up = close >= upper
        broke_down = close <= lower
        if machine.state == ARMED and not (broke_up or broke_down):
            machine.disarm()
        if machine.state == IDLE and (broke_up or broke_down):
            machine.arm()
        if machine.state != ARMED:
            return []

        vol = self._vol_ratio(ctx, bar.product, frame, period)
        vol_ok = math.isfinite(vol) and vol >= float(params["m_vol"])
        oi_ok = True
        if bool(params.get("oi_filter", False)):
            oi_ok = self._oi_ok(frame, float(params["oi_min"]))
        delta = float(params["delta_atr"])
        long_ok = allow_long and broke_up and close >= upper + delta * atr and vol_ok and oi_ok
        short_ok = allow_short and broke_down and close <= lower - delta * atr and vol_ok and oi_ok
        if long_ok == short_ok:             # 同时满足（不可能）或都不满足
            return []
        direction = 1 if long_ok else -1

        atr_1h = ctx.atr(bar.product, "1h")
        tick = ctx.price_tick(bar.product)
        if not (math.isfinite(atr_1h) and atr_1h > 0.0 and math.isfinite(tick) and tick > 0.0):
            return []
        if direction > 0:
            stop_raw = max(self.entry_stop_raw(close, 1, atr_1h), mid)
        else:
            stop_raw = min(self.entry_stop_raw(close, -1, atr_1h), mid)
        stop_dist = size_stop_dist(close, stop_raw, atr_1h, tick, self._cfg)
        stop_price = close - direction * stop_dist

        extension = (close - upper) if direction > 0 else (lower - close)
        score = min(1.0, max(0.0, extension) / atr) * 0.5 + min(1.0, max(0.0, vol) / 2.0) * 0.5
        machine.trigger()
        return [
            entry_signal(
                strategy=self.name,
                scale=self.scale,
                product=bar.product,
                period=period,
                direction=direction,
                bar_datetime=int(bar.datetime),
                ref_price=close,
                atr=float(atr_1h),
                stop_price=float(stop_price),
                score=float(score),
                reason="A_BREAKOUT_UP" if direction > 0 else "A_BREAKOUT_DOWN",
            )
        ]

    # -- 钩子与状态 -----------------------------------------------------------
    def on_position_closed(self, pos: PositionState) -> None:
        state = self._state(pos.product)
        state.need_reset = 1 if int(pos.direction) > 0 else -1
        if state.machine.state == IN_POSITION:
            state.machine.on_closed()
        elif state.machine.state == TRIGGERED:
            state.machine.on_rejected()

    def snapshot(self) -> dict:
        data = super().snapshot()
        data["products"] = {
            product: {"state": item.machine.state, "need_reset": int(item.need_reset)}
            for product, item in self._states.items()
        }
        return data

    def restore(self, data: dict) -> None:
        super().restore(data)
        for product, item in dict(data.get("products") or {}).items():
            state = self._state(str(product))
            if item.get("state") in STATES:
                state.machine.state = str(item["state"])
            state.need_reset = int(item.get("need_reset", 0) or 0)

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
    def _direction_allowed(mode: object, label: str) -> tuple[bool, bool]:
        """`regime` 参数口径（设计 §5.1）：same / not_against / off。"""
        text = str(mode)
        if text == "off":
            return True, True
        if label not in {"UP", "DOWN", "FLAT"}:
            # 预热不足/数据缺口：没有有效日线方向，任何方向过滤都必须拒绝（设计 §5.1）。
            return False, False
        if text == "same":
            return label == "UP", label == "DOWN"
        if text == "not_against":
            return label != "DOWN", label != "UP"
        return True, True

    @staticmethod
    def _vol_ratio(ctx, product: str, frame: pd.DataFrame, period: str) -> float:
        """量能：1H 用槽位归一量能；H4 用时段槽位（设计 §5.1）代替 1H 槽位，公式不变。"""
        if period == "1h":
            return float(ctx.vol_ratio(product))
        slots: list[str] = []
        for value in frame["datetime"].astype("int64").to_numpy():
            group = h4_group(from_ns(int(value)))
            slots.append("na" if group is None else f"h4-{int(group)}")
        series = slot_vol_ratio(frame["volume"], slots, frame["trading_day"])
        return _last(series)

    def _oi_ok(self, frame: pd.DataFrame, oi_min: float) -> bool:
        """持仓确认（设计 §5.3 第 5 条）：跨换月或样本不足即不通过。"""
        if "close_oi" not in frame:
            return False
        lookback = int(self.oi_lookback)
        if len(frame) < lookback + 2:
            return False
        contracts = frame["contract"].astype(str).to_numpy()
        oi = frame["close_oi"].astype(float).to_numpy()
        now = contracts[-1]
        if any(name != now for name in contracts[-(lookback + 1) :]):
            return False
        delta = float(oi[-1] - oi[-lookback - 1])
        diffs = np.abs(np.diff(oi))
        samples = diffs[contracts[1:] == now]
        if samples.size < int(self.oi_sma_len):
            return False
        scale = float(np.mean(samples[-int(self.oi_sma_len) :]))
        if not (math.isfinite(delta) and math.isfinite(scale)):
            return False
        return delta >= float(oi_min) * scale


#: 命令行与 `backtest.run` 约定：模块导出 `Strategy`。
Strategy = BreakoutStrategy

