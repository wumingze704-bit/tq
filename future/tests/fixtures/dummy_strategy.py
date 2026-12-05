"""测试用哑策略：仅用于验证回测引擎（设计 §7.1），不登记为研究策略、不进入 `strategies.toml`。

`N` 根通道突破：收盘高于前 `N` 根最高价做多、低于前 `N` 根最低价做空；收盘反向穿越时离场。
止损距离取 `2 × ATR(1H,20)`（价格单位），不做跳取整——本策略只用于验证撮合与账务，不代表任何策略表现。
"""

from __future__ import annotations

import math

from cta.models import Bar, Signal
from cta.strategies.base import Strategy, StrategyContext, entry_signal, exit_signal

#: 默认参与品种（回测命令行的 `--strategies` 仍决定策略名）。
PRODUCTS: tuple[str, ...] = ("c", "m")

#: 通道回看根数与止损 ATR 倍数（哑策略固定参数）。
LOOKBACK = 10
STOP_ATR = 2.0


class DummyStrategy(Strategy):
    """收盘突破前 `N` 根极值时入场、反向穿越时离场的哑策略（设计 §7.1 测试用）。"""

    name = "DUMMY"
    PRODUCTS = PRODUCTS

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": LOOKBACK + 30, "1d": 30}

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        frame = ctx.bars(bar.product, "1h", LOOKBACK + 2)
        if frame is None or len(frame) < LOOKBACK + 2:
            return []
        window = frame.iloc[:-1]  # 不含当前 K 线，无未来函数（规则页 K4）
        upper = float(window["high"].tail(LOOKBACK).max())
        lower = float(window["low"].tail(LOOKBACK).min())
        atr = ctx.atr(bar.product, "1h")
        if not math.isfinite(atr) or atr <= 0.0:
            return []
        pos = ctx.position(self.name, bar.product)
        if pos is not None:
            crossed = (pos.direction > 0 and bar.close < lower) or (pos.direction < 0 and bar.close > upper)
            if not crossed:
                return []
            return [
                exit_signal(
                    strategy=self.name,
                    scale=self.scale,
                    product=bar.product,
                    period="1h",
                    direction=int(pos.direction),
                    bar_datetime=bar.datetime,
                    ref_price=float(bar.close),
                    atr=atr,
                    reason="DUMMY_EXIT",
                )
            ]
        if bar.close > upper:
            return [self._entry(bar, +1, float(bar.close) - STOP_ATR * atr, atr, "DUMMY_BREAK_UP")]
        if bar.close < lower:
            return [self._entry(bar, -1, float(bar.close) + STOP_ATR * atr, atr, "DUMMY_BREAK_DOWN")]
        return []

    def _entry(self, bar: Bar, direction: int, stop_price: float, atr: float, reason: str) -> Signal:
        return entry_signal(
            strategy=self.name,
            scale=self.scale,
            product=bar.product,
            period="1h",
            direction=direction,
            bar_datetime=bar.datetime,
            ref_price=float(bar.close),
            atr=atr,
            stop_price=float(stop_price),
            score=0.5,
            reason=reason,
        )


class SignalOnlyStrategy(Strategy):
    """只出信号、不受持仓影响的哑策略（00-排查 X1 的仲裁前信号比较用）。

    每根已结算 1H 在 `ATR` 可用时发出 `ENTRY`，**不读取持仓**，因此不同 `trade_start`
    的运行在重叠区间的仲裁前信号必须逐条相同（设计 §7.1 切片等价性）。
    """

    name = "SIG"
    PRODUCTS = PRODUCTS

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": LOOKBACK + 30, "1d": 30}

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        atr = ctx.atr(bar.product, "1h")
        if not math.isfinite(atr) or atr <= 0.0:
            return []
        direction = 1 if bar.close >= bar.open else -1
        return [
            entry_signal(
                strategy=self.name,
                scale=self.scale,
                product=bar.product,
                period="1h",
                direction=direction,
                bar_datetime=bar.datetime,
                ref_price=float(bar.close),
                atr=float(atr),
                stop_price=float(bar.close) - direction * STOP_ATR * float(atr),
                score=0.5,
                reason="SIG_ONLY",
            )
        ]


#: 命令行约定：`--strategy-module tests.fixtures.dummy_strategy` 需要模块导出 `Strategy`。
Strategy = DummyStrategy


