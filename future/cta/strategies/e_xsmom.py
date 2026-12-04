"""策略 E：横截面动量轮动（设计 §5.7）。

- 每个交易周最后一个交易日日终（`on_day_end`）按横截面动量 z 值排名：`mom = ret(L 日) /
  (std(日收益, L 日) × √L)`，日收益用具体合约真实价格（换月日用新合约当日相对新合约前一日）。
- 只对当日 `ACTIVE` 且已预热的品种排名；ACTIVE 品种数 < `min_active` 时该周不产生新候选。
- 多头取排名前 K 且 `mom > mom_min`、`close_d > EMA60_d`；空头对称。候选在下一周有效。
- 入场：候选有效期内首根 1H 收盘位于 EMA20_1h 顺势一侧且收阳/收阴。
- 退出：下次排名跌出前 2K（多）/后 2K（空）时，下一交易日首根 1H 结算发出 EXIT。
- 风险标尺 H4（配置 `risk_period = "h4"`），信号周期 1H。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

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

#: 预热根数（设计 §5.7：L ≤ 60 个交易日；1H 用于 EMA20 择时）。
WARMUP_1H = 300
WARMUP_1D = 120


def _tail(series) -> float:
    """已结算窗格的最后一个值（规则页 R10：策略源码不得出现 pandas 尾索引写法）。"""
    return float(np.asarray(series, dtype=float)[-1])


def _iso_week(day: int) -> tuple[int, int]:
    moment = datetime(int(day) // 10000, (int(day) // 100) % 100, int(day) % 100)
    year, week, _ = moment.isocalendar()
    return int(year), int(week)


@dataclass
class _ProductState:
    """单品种状态：状态机、候选方向、待执行退出。"""

    machine: SignalMachine = field(default_factory=SignalMachine)
    candidate: int = 0            # 0 无候选 / +1 多 / −1 空
    pending_exit_day: int = 0     # 排名跌出 2K 后待执行退出的交易日
    emitted_day: int = 0          # 已在该交易日发出过退出（首根 1H）


class XSMomStrategy(Strategy):
    """横截面动量轮动（设计 §5.7）。"""

    name = "E"

    def __init__(self, cfg: Config, scale: str) -> None:
        super().__init__(cfg, scale)
        block = cfg.strategies.strategies.get(self.name)
        options = {} if block is None else dict(block.options)
        self.min_active = int(options.get("min_active", 15))
        self.ema_d = int(options.get("ema_d", 60))
        self.ema_1h = int(options.get("ema_1h", 20))
        self._states: dict[str, _ProductState] = {}
        self._momentum: dict[str, float] = {}
        self._long: set[str] = set()
        self._short: set[str] = set()
        self._long_rank: list[str] = []
        self._short_rank: list[str] = []
        self._rank_day = 0

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": WARMUP_1H, "h4": 60, "1d": WARMUP_1D}


    # -- 日终排名（设计 §5.7 第 1~2 条） --------------------------------------
    def on_day_end(self, ctx: StrategyContext, trading_day: int) -> None:
        if not self._is_week_end(ctx, trading_day):
            return
        self._rank_day = int(trading_day)
        self._long.clear()
        self._short.clear()
        self._long_rank = []
        self._short_rank = []
        self._momentum = {}

        active = [
            str(product)
            for product in ctx.active_products()
            if self.warmed_entry_allowed(ctx, str(product))
        ]
        # 设计 §5.7：ACTIVE 品种 < min_active 时该周不产生新候选（已有持仓按规则管理）。
        if len(active) < self.min_active:
            self._mark_exits(ctx, 2 * int(self.params["K"]))
            return

        scores: dict[str, float] = {}
        for product in active:
            mom = self._momentum_of(ctx, product)
            if mom is None or not math.isfinite(mom):
                continue
            scores[product] = float(mom)
        ordered = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        self._long_rank = [product for product, _ in ordered]
        self._short_rank = [product for product, _ in reversed(ordered)]
        self._momentum = dict(scores)

        k = int(self.params["K"])
        mom_min = float(self.params["mom_min"])
        for product, mom in ordered:
            if len(self._long) >= k:
                break
            if mom <= mom_min:
                continue
            if self._above_ema60(ctx, product):
                self._long.add(product)
        for product, mom in reversed(ordered):
            if len(self._short) >= k:
                break
            if mom >= -mom_min:
                continue
            if self._below_ema60(ctx, product):
                self._short.add(product)

        self._mark_exits(ctx, 2 * k)

    def _mark_exits(self, ctx: StrategyContext, keep: int) -> None:
        """排名跌出前 2K / 后 2K 的持仓：下一交易日首根 1H 结算退出（设计 §5.7 第 5 条）。"""
        long_keep = set(self._long_rank[:keep])
        short_keep = set(self._short_rank[:keep])
        next_day = int(ctx.next_trading_day())
        for product in list(self._states):
            pos = ctx.position(self.name, product)
            if pos is None:
                continue
            if pos.direction > 0 and product not in long_keep:
                self._states[product].pending_exit_day = next_day
            elif pos.direction < 0 and product not in short_keep:
                self._states[product].pending_exit_day = next_day

    def _is_week_end(self, ctx: StrategyContext, trading_day: int) -> bool:
        try:
            next_day = int(ctx.next_trading_day())
        except AttributeError:  # pragma: no cover - 兼容极简测试替身
            moment = datetime(
                int(trading_day) // 10000, (int(trading_day) // 100) % 100, int(trading_day) % 100
            )
            return moment.weekday() == 4
        return _iso_week(int(trading_day)) != _iso_week(int(next_day))

    def _momentum_of(self, ctx: StrategyContext, product: str) -> float | None:
        """`mom = ret(L 日) / (std(日收益, L 日) × √L)`（设计 §5.7，真实价格口径）。"""
        length = int(self.params["L"])
        daily = ctx.bars(product, "1d", length + 2)
        if daily is None or daily.empty or len(daily) < length + 1:
            return None
        if "contract" not in daily.columns:
            return None
        days = daily["trading_day"].astype("int64").to_numpy()
        contracts = daily["contract"].astype(str).to_numpy()
        window_days = days[-(length + 1) :]
        window_contracts = contracts[-(length + 1) :]
        closes: dict[str, dict[int, float]] = {}
        for contract in sorted(set(window_contracts.tolist())):
            frame = ctx.contract_series(str(contract), "1d", length + 30)
            if frame is None or frame.empty or "close" not in frame.columns:
                return None
            closes[str(contract)] = {
                int(day): float(close)
                for day, close in zip(
                    frame["trading_day"].astype("int64"), frame["close"].astype(float)
                )
            }
        returns: list[float] = []
        for index in range(1, length + 1):
            contract = str(window_contracts[index])
            now = closes.get(contract, {}).get(int(window_days[index]))
            # 换月日：新合约当日相对新合约前一交易日（设计 §5.7 第 1 条）。
            previous = closes.get(contract, {}).get(int(window_days[index - 1]))
            if now is None or previous is None or previous <= 0.0:
                return None
            returns.append(now / previous - 1.0)
        values = np.asarray(returns, dtype=float)
        deviation = float(np.std(values, ddof=0))
        if not math.isfinite(deviation) or deviation <= 0.0:
            return None
        cumulative = float(np.prod(1.0 + values) - 1.0)
        return cumulative / (deviation * math.sqrt(float(length)))

    def _daily_close(self, ctx: StrategyContext, product: str) -> tuple[float, float] | None:
        """(close_d, EMA60_d)，只用已结算日线（设计 §5.2）。"""
        daily = ctx.bars(product, "1d", self.ema_d + 5)
        if daily is None or daily.empty or len(daily) < self.ema_d:
            return None
        closes = daily["close"].astype(float)
        ema_d = _tail(ema(closes, self.ema_d))
        return float(_tail(closes)), float(ema_d)

    def _above_ema60(self, ctx: StrategyContext, product: str) -> bool:
        values = self._daily_close(ctx, product)
        return values is not None and values[0] > values[1]

    def _below_ema60(self, ctx: StrategyContext, product: str) -> bool:
        values = self._daily_close(ctx, product)
        return values is not None and values[0] < values[1]


    # -- 1H 择时（设计 §5.7 第 3~6 条） ---------------------------------------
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
                return [
                    exit_signal(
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
                        reason="E_RANK_EXIT",
                    )
                ]
            return []
        if machine.state == IN_POSITION:
            machine.on_closed()
        elif machine.state == TRIGGERED:
            machine.on_rejected()

        if not self.warmed_entry_allowed(ctx, bar.product):
            machine.on_context(False)
            state.candidate = 0
            return []

        candidate = 1 if bar.product in self._long else (-1 if bar.product in self._short else 0)
        state.candidate = candidate
        if candidate == 0:
            machine.on_context(False)
            return []

        if machine.state == GATED:
            machine.on_context(True)
        if machine.state == COOLDOWN:
            machine.on_cooldown_end()
        if machine.state == IDLE:
            machine.arm()               # 候选有效 → ARMED（设计 §5.1 状态机）

        closes = frame["close"].astype(float)
        line = _tail(ema(closes, self.ema_1h))
        close, open_price = float(bar.close), float(bar.open)
        if not math.isfinite(line):
            return []
        long_ok = candidate > 0 and close > line and close > open_price
        short_ok = candidate < 0 and close < line and close < open_price
        if not (long_ok or short_ok):
            return []

        risk_atr = float(ctx.risk_atr(bar.product, self.risk_period))
        tick = ctx.price_tick(bar.product)
        if not (math.isfinite(risk_atr) and risk_atr > 0.0 and math.isfinite(tick) and tick > 0.0):
            return []
        stop_raw = self.entry_stop_raw(close, candidate, risk_atr)
        stop_dist = size_stop_dist(close, stop_raw, risk_atr, tick, self._cfg)
        stop_price = close - candidate * stop_dist
        mom = float(self._momentum.get(bar.product, 0.0))
        score = min(1.0, abs(mom) / 2.0)
        machine.trigger()
        self._long.discard(bar.product)
        self._short.discard(bar.product)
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
                reason="E_XSMOM_LONG" if candidate > 0 else "E_XSMOM_SHORT",
            )
        ]


    # -- 钩子与状态 -----------------------------------------------------------
    def on_position_closed(self, pos: PositionState) -> None:
        state = self._state(pos.product)
        state.candidate = 0
        if state.machine.state == IN_POSITION:
            state.machine.on_closed()
        elif state.machine.state == TRIGGERED:
            state.machine.on_rejected()

    def snapshot(self) -> dict:
        data = super().snapshot()
        data["products"] = {
            product: {
                "state": item.machine.state,
                "candidate": int(item.candidate),
                "pending_exit_day": int(item.pending_exit_day),
                "emitted_day": int(item.emitted_day),
            }
            for product, item in self._states.items()
        }
        data["long"] = sorted(self._long)
        data["short"] = sorted(self._short)
        data["long_rank"] = list(self._long_rank)
        data["short_rank"] = list(self._short_rank)
        data["momentum"] = {key: float(value) for key, value in self._momentum.items()}
        data["rank_day"] = int(self._rank_day)
        return data

    def restore(self, data: dict) -> None:
        super().restore(data)
        for product, item in dict(data.get("products") or {}).items():
            state = self._state(str(product))
            if item.get("state") in STATES:
                state.machine.state = str(item["state"])
            state.candidate = int(item.get("candidate", 0) or 0)
            state.pending_exit_day = int(item.get("pending_exit_day", 0) or 0)
            state.emitted_day = int(item.get("emitted_day", 0) or 0)
        self._long = {str(item) for item in (data.get("long") or [])}
        self._short = {str(item) for item in (data.get("short") or [])}
        self._long_rank = [str(item) for item in (data.get("long_rank") or [])]
        self._short_rank = [str(item) for item in (data.get("short_rank") or [])]
        self._momentum = {
            str(key): float(value) for key, value in dict(data.get("momentum") or {}).items()
        }
        self._rank_day = int(data.get("rank_day", 0) or 0)

    def _state(self, product: str) -> _ProductState:
        key = str(product)
        if key not in self._states:
            self._states[key] = _ProductState()
        return self._states[key]


#: `backtest.run` 约定：模块导出 `Strategy`。
Strategy = XSMomStrategy

