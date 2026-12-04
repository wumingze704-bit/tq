"""策略 C：波动收缩突破（设计 §5.5）。

- 压缩识别：`BBW = (BOLL_up − BOLL_dn) / (BOLL_mid − adj[t])`（分母为真实价格，设计 §5.5 第 1 条），
  `rank` = BBW 在最近 `bbw_rank_len`（250）根中的分位；`rank ≤ q` 连续 ≥ `L` 根进入 `ARMED`，
  箱体取这段连续压缩期间的最高 high / 最低 low，压缩延续时继续更新。
- 触发：`close > box_high + trigger_atr × ATR`（多）/ `close < box_low − trigger_atr × ATR`（空），
  且槽位归一模量 `vol_ratio ≥ m_vol`，并按参数 `regime` 与 θ 过滤日线方向。
- 失效：`rank > q + invalid_q_add` 且未触发 → `IDLE`（设计 §5.5 第 6 条）。
- 策略只给 `stop_raw`，ATR 夹逼与跳取整由 `base.size_stop_dist`（设计 §4.6）执行。
- 只用已结算 K 线：末行必须就是当前结算的 1H（规则页 K4）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from cta.config import Config
from cta.indicators import bbw as bbw_series
from cta.indicators import bbw_rank, bollinger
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

#: 预热根数（设计 §5.5：BBW 分位窗口 250、BOLL 20）。
WARMUP_1H = 300


def _tail(series) -> float:
    """取已结算窗格的最后一个值（规则页 R10：策略源码不得出现 pandas 尾索引写法）。"""
    return float(np.asarray(series, dtype=float)[-1])


@dataclass
class _ProductState:
    """单品种状态：状态机、连续压缩根数与箱体。"""

    machine: SignalMachine = field(default_factory=SignalMachine)
    run: int = 0                  # 连续 `rank ≤ q` 的根数
    box_high: float = math.nan    # 压缩期最高 high
    box_low: float = math.nan     # 压缩期最低 low


class SqueezeStrategy(Strategy):
    """波动收缩 + 箱体突破（设计 §5.5）。"""

    name = "C"

    def __init__(self, cfg: Config, scale: str) -> None:
        super().__init__(cfg, scale)
        block = cfg.strategies.strategies.get(self.name)
        options = {} if block is None else dict(block.options)
        self.boll_len = int(options.get("boll_len", 20))
        self.boll_k = float(options.get("boll_k", 2.0))
        self.bbw_rank_len = int(options.get("bbw_rank_len", 250))
        self.trigger_atr = float(options.get("trigger_atr", 0.2))
        self.m_vol = float(options.get("m_vol", 1.2))
        self.invalid_q_add = float(options.get("invalid_q_add", 0.2))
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
        if len(frame) < max(self.bbw_rank_len + 1, self.boll_len + 2):
            machine.on_context(False)
            state.run = 0
            return []
        if "adj" not in frame.columns:
            # 设计 §5.5 第 1 条要求分母为真实价格；缺复权平移量即视为数据未就绪。
            machine.on_context(False)
            state.run = 0
            return []

        pos = ctx.position(self.name, bar.product)
        if pos is not None:
            if machine.can(IN_POSITION):
                machine.on_accepted()
            return []                       # C 无策略退出，交由统一止损（设计 §5.5）
        if machine.state == IN_POSITION:
            machine.on_closed()
        elif machine.state == TRIGGERED:
            machine.on_rejected()

        if not self.warmed_entry_allowed(ctx, bar.product):
            machine.on_context(False)
            state.run = 0
            return []

        closes = frame["close"].astype(float)
        upper, mid, lower = bollinger(closes, self.boll_len, self.boll_k)
        real_mid = mid - frame["adj"].astype(float)
        rank = bbw_rank(bbw_series(upper, mid, lower, real_mid), self.bbw_rank_len)
        rank_now = _tail(rank)
        atr = float(ctx.atr(bar.product, "1h"))
        if not (math.isfinite(rank_now) and math.isfinite(atr) and atr > 0.0):
            machine.on_context(False)
            state.run = 0
            return []

        q = float(self.params["q"])
        theta = float(self.params["theta"])
        regime = ctx.regime(bar.product, theta)
        label = "" if regime is None else str(regime)
        allow_long, allow_short = self._direction_allowed(self.params.get("regime", "off"), label)
        machine.on_context(bool(allow_long or allow_short))
        if machine.state == GATED:
            state.run = 0
            return []

        if machine.state == COOLDOWN:
            machine.on_cooldown_end()

        high = float(bar.high)
        low = float(bar.low)
        compressed = rank_now <= q
        if compressed:
            state.run += 1
        else:
            state.run = 0
            if machine.state == IDLE:       # 压缩中断：箱体作废，重新累计
                state.box_high = math.nan
                state.box_low = math.nan

        if machine.state == IDLE and state.run >= int(self.params["L"]):
            machine.arm()

        # 触发判定只用「本根之前」累积的箱体：突破根本身不得抬高自己的箱体。
        if machine.state == ARMED and math.isfinite(state.box_high) and math.isfinite(state.box_low):
            vol = float(ctx.vol_ratio(bar.product))
            vol_ok = math.isfinite(vol) and vol >= self.m_vol
            close = float(bar.close)
            long_ok = allow_long and vol_ok and close > state.box_high + self.trigger_atr * atr
            short_ok = allow_short and vol_ok and close < state.box_low - self.trigger_atr * atr
            if long_ok != short_ok:
                direction = 1 if long_ok else -1
                tick = ctx.price_tick(bar.product)
                if math.isfinite(tick) and tick > 0.0:
                    if direction > 0:
                        stop_raw = max(state.box_low, self.entry_stop_raw(close, 1, atr))
                    else:
                        stop_raw = min(state.box_high, self.entry_stop_raw(close, -1, atr))
                    stop_dist = size_stop_dist(close, stop_raw, atr, tick, self._cfg)
                    stop_price = close - direction * stop_dist
                    extension = (close - state.box_high) if direction > 0 else (state.box_low - close)
                    score = (
                        min(1.0, max(0.0, extension) / atr) * 0.5
                        + min(1.0, max(0.0, vol) / 2.0) * 0.5
                    )
                    machine.trigger()
                    return [
                        entry_signal(
                            strategy=self.name,
                            scale=self.scale,
                            product=bar.product,
                            period="1h",
                            direction=direction,
                            bar_datetime=int(bar.datetime),
                            ref_price=close,
                            atr=atr,
                            stop_price=float(stop_price),
                            score=float(score),
                            reason="C_SQUEEZE_UP" if direction > 0 else "C_SQUEEZE_DOWN",
                        )
                    ]

        # 未触发：压缩延续则把本根并入箱体；压缩解除且未触发则失效（设计 §5.5 第 6 条）。
        if compressed:
            state.box_high = high if not math.isfinite(state.box_high) else max(state.box_high, high)
            state.box_low = low if not math.isfinite(state.box_low) else min(state.box_low, low)
        elif machine.state == ARMED and rank_now > q + self.invalid_q_add:
            machine.disarm()
            state.run = 0
            state.box_high = math.nan
            state.box_low = math.nan
        return []



    # -- 钩子与状态 -----------------------------------------------------------
    def on_position_closed(self, pos: PositionState) -> None:
        state = self._state(pos.product)
        state.run = 0
        state.box_high = math.nan
        state.box_low = math.nan
        if state.machine.state == IN_POSITION:
            state.machine.on_closed()
        elif state.machine.state == TRIGGERED:
            state.machine.on_rejected()

    def snapshot(self) -> dict:
        data = super().snapshot()
        data["products"] = {
            product: {
                "state": item.machine.state,
                "run": int(item.run),
                "box_high": float(item.box_high),
                "box_low": float(item.box_low),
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
            state.run = int(item.get("run", 0) or 0)
            state.box_high = float(item.get("box_high", math.nan) or math.nan)
            state.box_low = float(item.get("box_low", math.nan) or math.nan)

    def _state(self, product: str) -> _ProductState:
        key = str(product)
        if key not in self._states:
            self._states[key] = _ProductState()
        return self._states[key]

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


#: `backtest.run` 约定：模块导出 `Strategy`。
Strategy = SqueezeStrategy

