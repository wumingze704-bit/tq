"""事件驱动 1H 回测引擎：与实盘共用策略、组合、风控、止损与换月判定代码。

设计 §7.1 回测引擎撮合规则：信号序列取 `RollMap.adjusted`（recompute，`end=E`），金额序列取所交易
具体合约的真实 1H；每根 1H 结算的时序与实盘主循环（设计 §2.3）同序；日终执行净值、Regime、`roll_plan`、
交易池重算与每月定投。本模块不导入 tqsdk。
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass, field, replace
from datetime import datetime, time, timedelta, timezone
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from backtest.costs import CostModel
from backtest.shadow import ShadowLedger
from cta import indicators
from cta.broker.base import ContractSpec
from cta.broker.sim import SimBroker, limit_prices
from cta.clock import TradingCalendar, from_ns
from cta.config import SCALE_RANK, Config
from cta.data.quality import suspicious_jump_days
from cta.data.roll import RollConfig, RollMap, roll_plan, shift_price_across_roll
from cta.data.sync import product_of
from cta.data.term import (
    annualized_roll_yield,
    expiry_days,
    liquidity_ok,
    select_next_contract,
)
from cta.data.store import KlineStore
from cta.guard import FLATTEN, AccountGuard
from cta.models import Bar, Fill, OrderIntent, PositionState, RollPlan
from cta.portfolio import REJECT_RISK, ArbitrationContext, Portfolio
from cta.regime import align_to_next_trading_day, regime_frame
from cta.risk import OrderFacts, RiskContext, RiskEngine, RiskState
from cta.stops import (
    BREAKEVEN,
    EXIT_GUARD,
    EXIT_HOLIDAY,
    EXIT_ROLL_ABORT,
    EXIT_STOP,
    EXIT_STRATEGY,
    EXIT_TIME,
    INITIAL,
    OPEN_PHASES,
    TRAILING,
    ContractMeta,
    StopManager,
    natural_day_gap,
)
from cta.strategies.base import ENTRY, Strategy, StrategyContext
from cta.universe import (
    ACTIVE,
    BacktestMarginSource,
    DailySnapshot,
    correlation_pairs,
    evaluate_snapshot,
    is_limit_locked,
    next_lock_exclude_days,
)

#: 时段首根（21:00、09:00、13:30）：开仓额外滑点（设计 §7.1）。
SESSION_OPEN_TIMES: tuple[time, ...] = (time(21, 0), time(9, 0), time(13, 30))

#: 北京时间时区（合约到期日等 epoch 字段的解释口径，规则页 K5）。
BEIJING = timezone(timedelta(hours=8))

#: 每月定投金额（规则页 C1：1,000 元按净值单位记账）。
MONTHLY_DEPOSIT = 1000.0

#: 交易池相关性统计窗口（交易日，设计 §7.1「预热与样本边界」）。
CORRELATION_WINDOW_DAYS = 60

#: 交易漏斗的状态键（设计 §7.3 健全性报告 S2）。
FUNNEL_STATES: tuple[str, ...] = ("GATED", "IDLE", "ARMED", "TRIGGERED", "IN_POSITION", "COOLDOWN")


def _day_of(value: object) -> int | None:
    """合约到期日等字段 → YYYYMMDD；支持纳秒/毫秒/秒时间戳与日期字符串，缺失返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, np.integer, np.floating)):
        number = float(value)
        if not math.isfinite(number):
            return None
        if number > 1e17:  # 纳秒（TqSdk 口径）
            moment = from_ns(int(number))
        elif number > 1e11:  # 毫秒
            moment = datetime.fromtimestamp(number / 1000.0, tz=BEIJING)
        elif number > 1e8:  # 秒
            moment = datetime.fromtimestamp(number, tz=BEIJING)
        else:
            return int(number) if number > 10000000 else None
        return moment.year * 10000 + moment.month * 100 + moment.day
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "nat"}:
        return None
    digits = text.replace("-", "").replace("/", "").replace(":", "").replace(" ", "")[:8]
    return int(digits) if digits.isdigit() else None


@dataclass(frozen=True)
class BacktestResult:
    """一次回测的原始输出（metrics.py 的输入）。"""

    trades: list[dict]
    equity_daily: list[dict]
    stats: dict = field(default_factory=dict)


class Market:
    """本地数据视图（设计 §7.1「数据」）：复权信号序列、具体合约真实价、日线聚合与合约元数据。"""

    def __init__(
        self, store: KlineStore, cfg: Config, end: int, *, roll: RollMap | None = None
    ) -> None:
        self.store = store
        self.cfg = cfg
        self.end = int(end)
        self.contracts: dict = dict(store.load_contracts())
        # D-59：同一次 Walk-Forward 的多个 run 可共享同一个 RollMap（全量合约序列只读一次）；
        # 未传入时保持每次运行独立缓存。
        # D-60：独立 RollMap 的原始读取上限 = 本次运行的 `data_end`，不越过数据边界（§3.5 第 8 条、S6）。
        self.roll = RollMap(store, read_end=self.end) if roll is None else roll
        self._signal: dict[str, pd.DataFrame] = {}
        self._splice: dict[str, pd.DataFrame] = {}
        self._daily: dict[str, pd.DataFrame] = {}
        self._real: dict[str, dict] = {}
        self._real_daily: dict[str, dict] = {}
        self._real_daily_days: dict[str, np.ndarray] = {}
        self._real_daily_frame: dict[str, pd.DataFrame] = {}
        self._specs: dict[str, ContractSpec] = {}
        self._jump: dict[str, set[int]] = {}
        self._lock_cache: dict[tuple[str, int], bool] = {}
        # D-64：交易池日终规则用到的只读 numpy 视图，按品种缓存一次，避免逐日整表转换。
        self._splice_arrays: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}
        self._splice_bounds: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self._daily_days: dict[str, list[int]] = {}
        self._daily_arrays: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}

    # -- 合约口径 -------------------------------------------------------------
    def spec(self, symbol: str) -> ContractSpec:
        symbol = str(symbol)
        if symbol not in self._specs:
            meta = self.contracts.get(symbol) or {}
            tick = float(meta.get("price_tick", math.nan))
            mult = float(meta.get("volume_multiple", math.nan))
            self._specs[symbol] = ContractSpec(symbol, tick, mult)
        return self._specs[symbol]

    def expire_day(self, symbol: str) -> int | None:
        return _day_of((self.contracts.get(str(symbol)) or {}).get("expire_datetime"))

    def limit_pct(self, product: str) -> float | None:
        item = self.cfg.universe.products.get(product)
        return None if item is None else float(item.limit_pct)

    def locked_recent(self, product: str, day: int, lookback: int, tol_ticks: float) -> bool:
        """近 `lookback` 个交易日内是否出现封板（设计 §4.2 规则 6 口径）。

        封板 = 一根 1H 的 `high == low` 且该价与涨跌停价相差 ≤ `tol_ticks` 跳；涨跌停价为该合约
        前一交易日真实收盘价 × (1 ± limit_pct)。`limit_pct` 为 nan 时不做封板判定。
        """
        key = (str(product), int(day))
        cached = self._lock_cache.get(key)
        if cached is not None:
            return cached
        pct = self.limit_pct(product)
        result = False
        if pct is not None and math.isfinite(pct):
            days = self.daily_days(product)
            stamp_days, high, low, contracts = self.splice_arrays(product)
            unique_days, starts = self.splice_day_bounds(product)
            if days and stamp_days.size:
                index = bisect_right(days, int(day)) - 1
                begin = max(0, index - int(lookback) + 1)
                _, close, _, _, _ = self.daily_arrays(product)
                for position in range(begin, index + 1):
                    if position <= 0 or position >= len(days) or position >= unique_days.size:
                        continue
                    prev_close = float(close[position - 1])
                    up, down = limit_prices(prev_close, pct)
                    if up is None and down is None:
                        continue
                    lo = int(starts[position])
                    hi = int(starts[position + 1]) if position + 1 < starts.size else int(stamp_days.size)
                    ticks: dict[str, float] = {}
                    for row_high, row_low, contract in zip(high[lo:hi], low[lo:hi], contracts[lo:hi]):
                        if row_high != row_low:
                            continue
                        tick = ticks.get(contract)
                        if tick is None:
                            tick = float(self.spec(contract).price_tick)
                            ticks[contract] = tick
                        if is_limit_locked(row_high, row_low, tick, up, down, tol_ticks=float(tol_ticks)):
                            result = True
                            break
                    if result:
                        break
        self._lock_cache[key] = result
        return result

    # -- 序列 -----------------------------------------------------------------
    def splice(self, product: str) -> pd.DataFrame:
        if product not in self._splice:
            self._splice[product] = self.roll.spliced(product, "1h", self.end)
        return self._splice[product]

    def signal_frame(self, product: str) -> pd.DataFrame:
        """复权 1H + ATR(1H,20) + 槽位归一量能（设计 §3.6、§4.6）。"""
        if product in self._signal:
            return self._signal[product]
        frame = self.roll.adjusted(product, "1h", self.end)
        if frame.empty:
            self._signal[product] = frame
            return frame
        out = frame.reset_index(drop=True).copy()
        period = int(self.cfg.settings.stops.atr_period)
        out["atr"] = indicators.atr_wilder(out["high"], out["low"], out["close"], period)
        out["vol_ratio"] = indicators.vol_ratio(
            out["volume"], indicators.slot_key(out["datetime"]), out["trading_day"]
        )
        self._signal[product] = out
        return out

    def real(self, symbol: str) -> dict:
        """具体合约真实 1H（设计 §3.5 第 7 条）：按 `datetime` 二分查找。"""
        symbol = str(symbol)
        if symbol not in self._real:
            # D-59：与 RollMap 共用全量原始缓存，`end` 只在切片处生效。
            frame = self.roll.raw_series(symbol, "1h", self.end)
            if frame.empty:
                self._real[symbol] = {"dt": np.zeros(0, dtype="int64")}
            else:
                frame = frame[frame["volume"] > 0]
                self._real[symbol] = {
                    "dt": frame["datetime"].astype("int64").to_numpy(),
                    "open": frame["open"].astype(float).to_numpy(),
                    "high": frame["high"].astype(float).to_numpy(),
                    "low": frame["low"].astype(float).to_numpy(),
                    "close": frame["close"].astype(float).to_numpy(),
                    "volume": frame["volume"].astype("int64").to_numpy(),
                    "open_oi": frame["open_oi"].astype("int64").to_numpy(),
                    "close_oi": frame["close_oi"].astype("int64").to_numpy(),
                    "day": frame["trading_day"].astype("int64").to_numpy(),
                }
        return self._real[symbol]

    def bar_at(self, symbol: str, dt: int) -> Bar | None:
        """具体合约在 `dt` 的已结算 1H（真实价格）；无成交返回 None。"""
        data = self.real(symbol)
        if data["dt"].size == 0:
            return None
        index = int(np.searchsorted(data["dt"], int(dt)))
        if index >= data["dt"].size or int(data["dt"][index]) != int(dt):
            return None
        return Bar(
            product="",
            period="1h",
            datetime=int(data["dt"][index]),
            trading_day=int(data["day"][index]),
            open=float(data["open"][index]),
            high=float(data["high"][index]),
            low=float(data["low"][index]),
            close=float(data["close"][index]),
            volume=int(data["volume"][index]),
            open_oi=int(data["open_oi"][index]),
            close_oi=int(data["close_oi"][index]),
            contract=str(symbol),
        )

    def real_daily(self, symbol: str) -> dict[int, dict]:
        """具体合约日线聚合（真实价）：`trading_day → {close, close_oi, volume, high, low}`。"""
        symbol = str(symbol)
        if symbol in self._real_daily:
            return self._real_daily[symbol]
        data = self.real(symbol)
        out: dict[int, dict] = {}
        if data["dt"].size == 0:
            return out
        for day in np.unique(data["day"]):
            mask = data["day"] == int(day)
            out[int(day)] = {
                "close": float(data["close"][mask][-1]),
                "close_oi": float(data["close_oi"][mask][-1]),
                "volume": float(data["volume"][mask].sum()),
                "high": float(data["high"][mask].max()),
                "low": float(data["low"][mask].min()),
            }
        self._real_daily[symbol] = out
        return out

    def daily_row_at(self, symbol: str, day: int) -> dict | None:
        """具体合约在交易日 `day` 及之前最近一根有成交的日线（真实价，设计 §5.8）。

        返回 `{trading_day, close, volume, close_oi, high, low}`；无可用数据返回 None。
        """
        symbol = str(symbol)
        data = self.real_daily(symbol)
        if not data:
            return None
        keys = self._real_daily_days.get(symbol)
        if keys is None:
            keys = np.array(sorted(int(item) for item in data), dtype=np.int64)
            self._real_daily_days[symbol] = keys
        index = int(np.searchsorted(keys, int(day), side="right")) - 1
        while index >= 0:
            key = int(keys[index])
            row = data[key]
            if float(row.get("volume", 0.0)) > 0.0:
                return {**row, "trading_day": key}
            index -= 1
        return None

    def real_daily_frame(self, symbol: str) -> pd.DataFrame:
        """具体合约真实日线（内存聚合，设计 §5.7 E 的日收益口径）。"""
        symbol = str(symbol)
        if symbol not in self._real_daily_frame:
            data = self.real_daily(symbol)
            rows = [
                {"trading_day": int(day), **row}
                for day, row in sorted(data.items())
            ]
            self._real_daily_frame[symbol] = pd.DataFrame(rows)
        return self._real_daily_frame[symbol]

    def daily(self, product: str) -> pd.DataFrame:
        """主连日线（由复权 1H 按交易日合成，设计 §3.6）：含封板标记与所属合约。"""
        if product in self._daily:
            return self._daily[product]
        frame = self.splice(product)
        if frame.empty:
            self._daily[product] = pd.DataFrame()
            return self._daily[product]
        body = frame.assign(lock=(frame["high"] == frame["low"]))
        grouped = body.groupby("trading_day", sort=True)
        out = pd.DataFrame(
            {
                "datetime": grouped["datetime"].last(),
                "open": grouped["open"].first(),
                "high": grouped["high"].max(),
                "low": grouped["low"].min(),
                "close": grouped["close"].last(),
                "volume": grouped["volume"].sum(),
                "close_oi": grouped["close_oi"].last(),
                "contract": grouped["contract"].last(),
                "lock": grouped["lock"].any(),
            }
        ).reset_index()
        self._daily[product] = out
        return out

    # -- D-64：只读 numpy 视图（逐日规则复用） --------------------------------
    def splice_arrays(self, product: str) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """拼接序列的 `(trading_day, high, low, contract)` numpy 视图（只读，按品种缓存一次）。"""
        key = str(product)
        cached = self._splice_arrays.get(key)
        if cached is not None:
            return cached
        frame = self.splice(key)
        if frame.empty:
            empty = np.empty(0)
            cached = (np.empty(0, dtype=np.int64), empty, empty, np.empty(0, dtype=object))
        else:
            cached = (
                frame["trading_day"].astype("int64").to_numpy(),
                frame["high"].astype(float).to_numpy(),
                frame["low"].astype(float).to_numpy(),
                frame["contract"].astype(str).to_numpy(),
            )
        self._splice_arrays[key] = cached
        return cached
    def splice_day_bounds(self, product: str) -> tuple[np.ndarray, np.ndarray]:
        """拼接序列的逐交易日起点：`(unique_days, starts)`，`starts[i]` 为第 i 个交易日的首行下标。"""
        key = str(product)
        cached = self._splice_bounds.get(key)
        if cached is not None:
            return cached
        stamp_days, _, _, _ = self.splice_arrays(product)
        if stamp_days.size == 0:
            cached = (np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64))
        else:
            change = np.flatnonzero(np.diff(stamp_days)) + 1
            starts = np.concatenate((np.zeros(1, dtype=np.int64), change.astype(np.int64)))
            cached = (stamp_days[starts], starts)
        self._splice_bounds[key] = cached
        return cached



    def daily_days(self, product: str) -> list[int]:
        """主连日线的交易日列表（升序，按品种缓存一次；供 `bisect` 定位）。"""
        key = str(product)
        cached = self._daily_days.get(key)
        if cached is None:
            frame = self.daily(key)
            cached = [] if frame.empty else [int(value) for value in frame["trading_day"]]
            self._daily_days[key] = cached
        return cached

    def daily_arrays(
        self, product: str
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """主连日线的 `(trading_day, close, close_oi, volume, contract)` numpy 视图（按品种缓存一次）。"""
        key = str(product)
        cached = self._daily_arrays.get(key)
        if cached is not None:
            return cached
        frame = self.daily(key)
        if frame.empty:
            empty = np.empty(0)
            cached = (
                np.empty(0, dtype=np.int64),
                empty,
                empty,
                empty,
                np.empty(0, dtype=object),
            )
        else:
            cached = (
                frame["trading_day"].astype("int64").to_numpy(),
                frame["close"].astype(float).to_numpy(),
                frame["close_oi"].astype(float).to_numpy(),
                frame["volume"].astype(float).to_numpy(),
                frame["contract"].astype(str).to_numpy(),
            )
        self._daily_arrays[key] = cached
        return cached


    def gap_days(self, product: str) -> set[int]:
        """缺口交易日（设计 §7.1：缺口所在交易日不产生信号）。

        以每个交易日的有成交槽位数为准：少于众数且前后交易日完整的日子记为缺口。
        """
        frame = self.splice(product)
        if frame.empty:
            return set()
        counts = frame.groupby("trading_day")["datetime"].count()
        expected = int(counts.mode().iloc[0])
        days = [int(day) for day in counts.index]
        values = [int(value) for value in counts]
        gaps: set[int] = set()
        for index, count in enumerate(values):
            if count >= expected:
                continue
            neighbours = []
            if index > 0:
                neighbours.append(values[index - 1])
            if index + 1 < len(values):
                neighbours.append(values[index + 1])
            if neighbours and max(neighbours) >= expected:
                gaps.add(days[index])
        return gaps

    def jump_days(self, product: str) -> set[int]:
        """可疑跳变交易日（设计 01-data.md §3.7）：当日禁止该品种开仓。"""
        if product not in self._jump:
            rules = self.cfg.universe.rules
            self._jump[product] = suspicious_jump_days(
                self.splice(product),
                self.limit_pct(product),
                float(rules.jump_quantile),
                int(rules.jump_window_days),
            )
        return self._jump[product]


def _resample(frame: pd.DataFrame, period: str) -> pd.DataFrame:
    """复权 1H → H4 时段线 / 1D（设计 §3.6）：`available_from` 为该组最后一根 1H 的 datetime。"""
    if frame.empty:
        return frame
    if period == "1h":
        return frame
    body = frame.copy()
    if period == "h4":
        body["group"] = [
            _h4_group_of(int(dt)) for dt in body["datetime"].astype("int64").to_numpy()
        ]
        body = body[body["group"] >= 0]
        keys = ["trading_day", "group"]
    elif period == "1d":
        keys = ["trading_day"]
    else:  # pragma: no cover - 调用方只传合法周期
        raise ValueError(f"不支持的周期 {period!r}")
    grouped = body.groupby(keys, sort=True)
    out = pd.DataFrame(
        {
            "datetime": grouped["datetime"].first(),
            "available_from": grouped["datetime"].last(),
            "trading_day": grouped["trading_day"].first(),
            "open": grouped["open"].first(),
            "high": grouped["high"].max(),
            "low": grouped["low"].min(),
            "close": grouped["close"].last(),
            "volume": grouped["volume"].sum(),
            "open_oi": grouped["open_oi"].first(),
            "close_oi": grouped["close_oi"].last(),
            "contract": grouped["contract"].last(),
        }
    ).reset_index(drop=True)
    return out.sort_values("available_from").reset_index(drop=True)


def _h4_group_of(dt: int) -> int:
    """K 线起点 → H4 分组（0 夜盘 / 1 上午 / 2 下午，数据驱动，设计 §3.6）；不在时间窗返回 -1。"""
    from cta.clock import h4_group as _group

    value = _group(from_ns(int(dt)))
    return -1 if value is None else int(value)


class StrategyContextView(StrategyContext):
    """只读上下文（设计 §2.6）：由引擎在每个结算时刻驱动，禁止写入。"""

    def __init__(self, engine: "BacktestEngine") -> None:
        self._engine = engine

    @property
    def trading_day(self) -> int:
        return int(self._engine.current_day)

    def bars(self, product: str, period: str, n: int) -> pd.DataFrame:
        return self._engine.bars_view(product, period, n)

    def atr(self, product: str, period: str, n: int = 20) -> float:
        return self._engine.atr_value(product, period)

    def regime(self, product: str, theta: float) -> str:
        return self._engine.regime_value(product, float(theta))

    def adx_d(self, product: str) -> float:
        return self._engine.adx_value(product)

    def vol_ratio(self, product: str) -> float:
        return self._engine.vol_ratio_value(product)

    def contract_series(self, contract: str, period: str, n: int) -> pd.DataFrame:
        return self._engine.contract_series(contract, period, n)

    def price_tick(self, product: str) -> float:
        return self._engine.price_tick_value(product)

    def position(self, strategy: str, product: str):
        return self._engine.position_of(strategy, product)

    def term(self, product: str) -> float | None:
        return self._engine.term_value(str(product))

    def active_products(self) -> list[str]:
        return self._engine.active_products_value()

    def warmed(self, product: str) -> bool:
        return self._engine.warmed_value(str(product))

    def risk_atr(self, product: str, period: str) -> float:
        return self._engine.atr_value(str(product), str(period))

    def next_trading_day(self) -> int:
        """当前交易日之后第一个交易日（设计 §5.7 周排名边界、§5.9 候选有效期）。"""
        return self._engine.next_trading_day_value()


class BacktestEngine:
    """事件驱动 1H 回测（设计 §7.1）：时序、成交、换月、资金与交易池均与实盘同构。"""

    def __init__(
        self,
        cfg: Config,
        store: KlineStore,
        strategies: Sequence[Strategy],
        *,
        cost: CostModel,
        data_end: int,
        history_start: int | None = None,
        trade_start: int | None = None,
        data_start: int | None = None,
        no_universe: bool = False,
        capital: float = 30000.0,
        calendar: TradingCalendar | None = None,
        products: Sequence[str] | None = None,
        scale_plan: Mapping[int, str] | None = None,
        roll: RollMap | None = None,
    ) -> None:
        self.cfg = cfg
        self.store = store
        self.cost = cost
        self.data_end = int(data_end)
        # 设计 §7.1「预热与样本边界」：history_start 起算指标/Regime/交易池/策略状态；
        # trade_start 起才允许开仓、记录净值与绩效。`data_start` 为第一代参数名，等价于 trade_start。
        self.history_start = int(history_start or 0)
        start = trade_start if trade_start is not None else data_start
        self.trade_start = int(start or 0)
        self.data_start = self.trade_start
        self.scale_plan = sorted((int(day), str(scale)) for day, scale in (scale_plan or {}).items())
        #: 逐折选中的尺度（不含风控强制收紧），实际参数见 `_sync_scales`（设计 §5.14）。
        self._base_scale: dict[str, str] = {}
        self.no_universe = bool(no_universe)
        self.market = Market(store, cfg, self.data_end, roll=roll)
        # D-64：交易池日终规则共用的保证金口径（合约元数据只读一次，不再逐日重载）。
        self._margin_source = BacktestMarginSource(self.cfg.costs, contracts=self.market.contracts)
        self.calendar = calendar or TradingCalendar.load(store.calendar_path)
        self.strategies = {strategy.name: strategy for strategy in strategies}
        names = set(products or ())
        for strategy in strategies:
            names.update(self._products_of(strategy))
        self.products = sorted(names)
        self.ctx = StrategyContextView(self)
        self.stops = StopManager(cfg)
        self.risk = RiskEngine(cfg)
        self.portfolio = Portfolio(cfg, self.risk)
        self.guard = AccountGuard(cfg, capital=capital)
        self.state = RiskState(equity=float(capital))
        self.broker = SimBroker(cfg, cost)
        #: 影子账本（设计 §4.7）：HALT_NEW / 策略暂停 / WATCH / 被拒 ENTRY 的撮合与 R 记账。
        self.shadow = ShadowLedger(cfg, cost, self.guard, self.market.spec)
        self.cash = float(capital)
        self.equity = float(capital)
        self.prev_equity = float(capital)
        self.current_day = 0
        self.current_dt = 0
        self.trades: list[dict] = []
        self.equity_daily: list[dict] = []
        self.pending_rolls: dict[str, RollPlan] = {}
        self.roll_legs: dict[str, Fill] = {}
        self.universe_status: dict[str, str] = {}
        self.universe_history: dict[int, dict[str, str]] = {}
        self.universe_decision: dict[str, object] = {}
        #: 仲裁前信号日志（设计 §7.1 切片等价测试：只比较仲裁前信号）。
        self.signals_log: list[dict] = []
        #: 信号漏斗按（交易日, 策略）累计（设计 §7.3 S2）。
        self.funnel: dict[tuple[int, str], dict] = {}
        #: 品种预热完成日（设计 §7.1：只由数据与 warmup_bars 决定，与 trade_start 无关）。
        self._warmup_day: dict[str, int] = {}
        self.stats: dict = {
            "entry_abandon": 0,
            "pre_trade": 0,
            "gap_over_1r": 0,
            "blocked_exits": 0,
            "roll_ref_shift": 0,
            "margin_peak": 0.0,
            "margin_sum": 0.0,
            "margin_days": 0,
            "positions_sum": 0,
            "rejects": {},
        }
        self._frames: dict[str, pd.DataFrame] = {}
        self._period_frames: dict[tuple[str, str], pd.DataFrame] = {}
        self._index_of: dict[str, dict[int, int]] = {}
        self._gap: dict[str, set[int]] = {}
        self._jump: dict[str, set[int]] = {}
        self._timeline: dict[int, list[tuple[str, int]]] = {}
        self._day_first: dict[str, dict[int, int]] = {}
        self._day_second: dict[str, dict[int, int]] = {}
        self._regime: dict[tuple[str, float], dict[int, str]] = {}
        self._adx: dict[str, dict[int, float]] = {}
        self._term_today: dict[str, float | None] = {}
        self._term_effective: dict[tuple[str, int], float | None] = {}
        self._day_end_active = False
        self._scope: dict[str, frozenset[str]] = {}
        self._limits: dict[tuple[str, int], tuple[float | None, float | None]] = {}
        self._t_bars: dict[str, int] = {}
        self._spike_block: dict[str, int] = {}
        self._intents: dict[str, tuple[OrderIntent, float]] = {}
        self._entry_fee: dict[str, float] = {}
        self._last_bars: dict[str, Bar] = {}
        self._lock_days: dict[str, int] = {}
        #: 每个品种为 ACTIVE 的交易日集合（设计 §7.3 S1：覆盖率只统计已可交易品种）。
        self._active_days: dict[str, set[int]] = {}
        self._roll_block: dict[str, bool] = {}
        self.roll_abort: set[str] = set()
        #: 月度相关对（设计 §4.3、§7.1 时序第 2 条）：月终计算，作用于之后的交易日。
        self.correlation_pairs: frozenset[frozenset[str]] = frozenset()
        #: 同交易日平今规避的待执行退出（设计 §4.6）：product → 离场原因。
        self._deferred_exit: dict[str, str] = {}
        #: 具体合约日线 close_oi 缓存（规则 13 次主力判定，避免逐日重读 CSV）。
        self._oi_tables: dict[str, dict[int, int]] = {}
        # D-64：日终规则用到的只读 numpy 视图（按品种缓存一次）。
        self._atr_cache: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self._roll_arrays_cache: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self._contracts_cache: dict[str, tuple[str, ...]] = {}
        self._day_list: dict[str, list[int]] = {}
        self._lock_cache: dict[tuple[str, int], bool] = {}
        self._prepare()

    # -- 数据准备 -------------------------------------------------------------
    def _products_of(self, strategy: Strategy) -> tuple[str, ...]:
        """策略作用范围（设计 §5.1、规则页 C3a）：不设品种白名单。

        测试替身可显式给出 `PRODUCTS`；真实策略一律作用于 `permitted_exchanges` 内的
        全部候选品种（交易池在日终按 §4.2 重算，开仓前由 RiskEngine 限制为 ACTIVE）。
        """
        explicit = tuple(getattr(strategy, "PRODUCTS", ()) or ())
        if explicit:
            return explicit
        block = self.cfg.strategies.strategies.get(strategy.name)
        if block is None:
            return ()
        return tuple(self.cfg.universe.candidate_products())

    def _owns(self, strategy: Strategy, product: str) -> bool:
        """该策略是否作用于该品种（结果缓存，避免逐根 K 线重复展开候选列表）。"""
        scope = self._scope.get(str(strategy.name))
        if scope is None:
            scope = frozenset(self._products_of(strategy))
            self._scope[str(strategy.name)] = scope
        return str(product) in scope

    def _prepare(self) -> None:
        thetas: set[float] = {0.4}
        for strategy in self.strategies.values():
            block = self.cfg.strategies.strategies.get(strategy.name)
            if block is None:
                continue
            for params in block.params.values():
                if "theta" in params:
                    thetas.add(float(params["theta"]))
        available: list[str] = []
        for product in self.products:
            frame = self.market.signal_frame(product)
            if frame is None or frame.empty:
                continue
            frame = frame.reset_index(drop=True)
            # 设计 §7.1「预热与样本边界」：history_start 之前的数据只用于指标/Regime/交易池的起算，
            # 不进入事件时间线；trade_start 之前的 K 线照常推进策略状态机（信号在仲裁前丢弃，PRE_TRADE）。
            if self.history_start:
                frame = frame.loc[frame["trading_day"].ge(int(self.history_start))].reset_index(drop=True)
            if frame.empty:
                continue
            self._frames[product] = frame
            self._index_of[product] = {
                int(dt): index for index, dt in enumerate(frame["datetime"].astype("int64"))
            }
            self._gap[product] = self.market.gap_days(product)
            self._jump[product] = self.market.jump_days(product)
            for index, row in enumerate(frame.itertuples(index=False)):
                self._timeline.setdefault(int(row.datetime), []).append((product, index))
            self._warmup_day[product] = self._warmup_completion_day(product, frame)
            self._build_day_slots(product, frame)
            daily = self._daily_adjusted(product, frame)
            table = regime_frame(daily, self.cfg.settings.regime, sorted(thetas))
            days = [int(day) for day in daily.index]
            for theta in sorted(thetas):
                labels = align_to_next_trading_day(table[f"regime_{theta}"], days)
                self._regime[(product, theta)] = {
                    int(day): (None if value is None else str(value))
                    for day, value in labels.items()
                }
            adx = align_to_next_trading_day(table["adx_d"], days)
            self._adx[product] = {
                int(day): float(value) for day, value in adx.items() if float(value) == float(value)
            }
            available.append(product)
        self.products = available

    def _warmup_requirements(self, product: str) -> tuple[int, int]:
        """该品种全部启用策略与交易池统计所需的 (1H 根数, 交易日数)（设计 §7.1）。

        `warmup_bars()` 的 `h4` 需求换算为交易日（每交易日最多 3 根 H4 时段线），
        与 `1d` 统计窗口一起计入交易日下限，避免 H4 尺度策略在 H4 窗口未满时被判为已预热。
        """
        bars_1h = 0
        bars_1d = 0
        for strategy in self.strategies.values():
            if not self._owns(strategy, product):
                continue
            need = strategy.warmup_bars()
            bars_1h = max(bars_1h, int(need.get("1h", 0) or 0))
            bars_1d = max(bars_1d, int(need.get("1d", 0) or 0))
            bars_4h = int(need.get("h4", 0) or 0)
            if bars_4h > 0:
                bars_1d = max(bars_1d, int(math.ceil(bars_4h / 3.0)))
        regime = self.cfg.settings.regime
        bars_1d = max(
            bars_1d,
            int(regime.ema_slow) + int(regime.slope_lookback),
            int(self.cfg.universe.rules.liq_window_days),
            CORRELATION_WINDOW_DAYS,
        )
        return bars_1h, bars_1d

    def _warmup_completion_day(self, product: str, frame: pd.DataFrame) -> int:
        """预热完成日：1H 根数与交易日统计窗口同时满足的首个交易日（设计 §7.1）。

        只由数据与 `warmup_bars` 决定，与 `trade_start` 无关；数据不足时返回一个永不满足的日期。
        """
        need_1h, need_days = self._warmup_requirements(product)
        counts = frame.groupby("trading_day", sort=True)["datetime"].count()
        bars = 0
        seen_days = 0
        for day, count in zip(counts.index, counts.to_numpy()):
            bars += int(count)
            seen_days += 1
            if bars >= need_1h and seen_days >= need_days:
                return int(day)
        return 99999999

    def _trading(self) -> bool:
        """当前交易日是否已进入可交易区间（trade_start 起才记录净值与开仓）。"""
        return int(self.trade_start) <= 0 or int(self.current_day) >= int(self.trade_start)

    def warmed_value(self, product: str) -> bool:
        """`ctx.warmed()`：该品种全部所需指标已有效（设计 §7.1、§5.1）。"""
        day = self._warmup_day.get(str(product))
        return bool(day is not None and int(self.current_day) >= int(day))

    def active_products_value(self) -> list[str]:
        """当日 ACTIVE 品种（前一交易日日终结果，设计 §4.2）。"""
        if self.no_universe:
            return [product for product in self.products if self.warmed_value(product)]
        return [product for product, status in self.universe_status.items() if status == ACTIVE]

    def _apply_scale_plan(self, day: int) -> None:
        """折边界只切换尺度，不重置策略状态（设计 §5.14、§7.1）。"""
        chosen = ""
        for boundary, scale in self.scale_plan:
            if int(day) >= int(boundary):
                chosen = str(scale)
        if chosen:
            for name in self.strategies:
                self._base_scale[str(name)] = chosen
        self._sync_scales()

    def _sync_scales(self) -> None:
        """逐折尺度与风控强制尺度合成实际参数（设计 §5.14、§4.7）。

        `NORMAL`/`CAUTION` 由 `AccountGuard` 决定，策略连亏降档由同一状态机记录；两者都
        只能把尺度向保守方向收紧。尺度切换只影响新信号，因此每根 1H 结算前重新同步，
        `set_scale` 只替换参数、不重置策略状态。
        """
        for name, strategy in self.strategies.items():
            base = str(self._base_scale.get(str(name), str(strategy.scale)))
            forced = str(self.guard.strategy_scale(str(name), base))
            scale = forced if SCALE_RANK.get(forced, 0) < SCALE_RANK.get(base, 0) else base
            if str(strategy.scale) != scale:
                strategy.set_scale(scale)

    def _funnel_count(self, strategy: str, day: int, state: str, signals: Sequence) -> None:
        """信号漏斗按（交易日, 策略）累计，供 sanity S2/S3 使用（设计 §7.3）。

        `TRIGGERED` 按「仲裁前的 ENTRY 信号数」累计（与设计 §7.3 的口径一致），而不是读取
        策略状态机的当前状态：状态机在成交后才进入 `IN_POSITION`，且部分策略不经过
        `TRIGGERED` 中间态，按状态计会恒为 0，使 S2/S3 形同虚设（D-27）。
        """
        bucket = self.funnel.setdefault(
            (int(day), str(strategy)),
            {**{name: 0 for name in FUNNEL_STATES}, "ENTRY": 0, "EXIT": 0, "PRE_TRADE": 0},
        )
        if state in FUNNEL_STATES and str(state) != "TRIGGERED":
            bucket[state] = int(bucket.get(state, 0)) + 1
        entries = 0
        for signal in signals:
            kind = str(getattr(signal, "kind", ""))
            if kind:
                bucket[kind] = int(bucket.get(kind, 0)) + 1
                if kind == "ENTRY":
                    entries += 1
        if entries:
            bucket["TRIGGERED"] = int(bucket.get("TRIGGERED", 0)) + int(entries)

    def _drop_pre_trade(self, signals: Sequence) -> None:
        """trade_start 之前的信号在进入仲裁前丢弃，计入漏斗 PRE_TRADE（设计 §7.1）。"""
        for signal in signals:
            bucket = self.funnel.setdefault(
                (int(self.current_day), str(signal.strategy)),
                {**{name: 0 for name in FUNNEL_STATES}, "ENTRY": 0, "EXIT": 0, "PRE_TRADE": 0},
            )
            bucket["PRE_TRADE"] = int(bucket.get("PRE_TRADE", 0)) + 1
        self.stats["pre_trade"] = int(self.stats.get("pre_trade", 0)) + len(signals)

    def _daily_adjusted(self, product: str, frame: pd.DataFrame) -> pd.DataFrame:
        """复权日线（Regime 与日线指标只用复权序列，设计 §5.2）。"""
        del product
        out = _resample(frame, "1d").set_index("trading_day")
        return out.loc[:, ["open", "high", "low", "close", "volume", "close_oi", "contract"]]

    def _build_day_slots(self, product: str, frame: pd.DataFrame) -> None:
        first: dict[int, int] = {}
        second: dict[int, int] = {}
        day_bars: dict[int, list[int]] = {}
        for dt, day in zip(frame["datetime"].astype("int64"), frame["trading_day"].astype("int64")):
            day_bars.setdefault(int(day), []).append(int(dt))
            first.setdefault(int(day), int(dt))
        for day, stamps in day_bars.items():
            session = [dt for dt in sorted(stamps) if time(9, 0) <= from_ns(dt).time() < time(15, 0)]
            if len(session) >= 2:
                second[day] = session[1]
        self._day_first[product] = first
        self._day_second[product] = second

    def _period_frame(self, product: str, period: str) -> pd.DataFrame:
        if period == "1h":
            return self._frames.get(product, pd.DataFrame())
        key = (product, period)
        if key not in self._period_frames:
            frame = _resample(self._frames[product], period)
            if not frame.empty:
                period_atr = int(self.cfg.settings.stops.atr_period)
                frame["atr"] = indicators.atr_wilder(frame["high"], frame["low"], frame["close"], period_atr)
            self._period_frames[key] = frame
        return self._period_frames[key]

    # -- StrategyContext -------------------------------------------------------
    def bars_view(self, product: str, period: str, n: int) -> pd.DataFrame:
        frame = self._period_frame(product, period)
        if frame is None or frame.empty:
            return pd.DataFrame()
        if period == "1h":
            index = self._index_of.get(product, {}).get(int(self.current_dt))
            if index is None:
                index = len(frame) - 1
            start = max(0, index + 1 - int(n))
            return frame.iloc[start : index + 1]
        usable = frame[frame["available_from"] <= int(self.current_dt)]
        return usable.iloc[-int(n) :]

    def atr_value(self, product: str, period: str) -> float:
        frame = self._period_frame(product, period)
        if frame is None or frame.empty or "atr" not in frame:
            return math.nan
        if period == "1h":
            index = self._index_of.get(product, {}).get(int(self.current_dt))
            if index is None:
                return math.nan
            return float(frame["atr"].iloc[index])
        usable = frame[frame["available_from"] <= int(self.current_dt)]
        if usable.empty:
            return math.nan
        return float(usable["atr"].iloc[-1])

    def regime_value(self, product: str, theta: float) -> str | None:
        """当前交易日的日线方向；预热不足或数据缺口返回 None（策略必须 GATED）。

        设计 §5.1：`on_day_end(ctx, d)` 中返回包含交易日 d 的日终结果，`on_bar` 中返回前一
        交易日日终结果。日终结果按 §5.2 作用于 d 之后第一个交易日，因此日终模式下读取
        `d + 1` 这一行的值。
        """
        table = self._regime.get((product, float(theta)), {})
        if self._day_end_active:
            return table.get(self._next_day())
        return table.get(int(self.current_day))

    def adx_value(self, product: str) -> float:
        table = self._adx.get(product, {})
        if self._day_end_active:
            return float(table.get(self._next_day(), math.nan))
        return float(table.get(int(self.current_day), math.nan))

    def term_value(self, product: str) -> float | None:
        """年化展期收益（设计 §5.8、§5.9）：日终模式返回包含当日的结果，`on_bar` 返回前一
        交易日日终结果（作用于当前交易日）。"""
        if self._day_end_active:
            return self._term_today.get(str(product))
        return self._term_effective.get((str(product), int(self.current_day)))

    def next_trading_day_value(self) -> int:
        return int(self._next_day())

    def vol_ratio_value(self, product: str) -> float:
        frame = self._frames.get(product)
        if frame is None or frame.empty:
            return math.nan
        index = self._index_of.get(product, {}).get(int(self.current_dt))
        if index is None:
            return math.nan
        return float(frame["vol_ratio"].iloc[index])

    def contract_series(self, contract: str, period: str, n: int) -> pd.DataFrame:
        if str(period) == "1d":
            # 设计 §5.7：E 的日收益用真实价格；用内存日线聚合避免逐次读 CSV。
            frame = self.market.real_daily_frame(str(contract))
        else:
            frame = self.market.roll.raw_series(str(contract), period, self.data_end)
        if frame.empty:
            return frame
        usable = frame[frame["trading_day"] <= int(self.current_day)]
        return usable.iloc[-int(n) :]

    def price_tick_value(self, product: str) -> float:
        """当前结算时刻该品种所交易具体合约的最小变动价位（设计 §2.6、§4.6）。"""
        frame = self._frames.get(product)
        index = self._index_of.get(product, {}).get(int(self.current_dt))
        if frame is None or index is None:
            return math.nan
        contract = str(frame["contract"].iloc[index])
        return float(self.market.spec(contract).price_tick)

    def position_of(self, strategy: str, product: str) -> PositionState | None:
        """该策略在该品种上的在仓状态；已平仓（CLOSED）或不属于该策略时返回 None（设计 §5.1）。"""
        pos = self.stops.positions.get(product)
        if pos is None or pos.strategy != strategy:
            return None
        return pos if pos.phase in OPEN_PHASES else None

    # -- 主循环 ---------------------------------------------------------------
    def run(self) -> BacktestResult:
        """按时间推进全部 1H 结算（设计 §7.1「时序」）。"""
        for dt in sorted(self._timeline):
            self._step(int(dt))
        if self.current_day:
            self._end_day()
        self._close_shadow_tail()
        self._finalize_stats()
        return BacktestResult(self.trades, self.equity_daily, dict(self.stats))

    def _shadow_market(self, pairs: Sequence[tuple[str, str]]) -> tuple[dict, dict]:
        """为影子账本取该根真实 K 线与涨跌停价（设计 §4.7、§7.1）。"""
        bars: dict[str, Bar] = {}
        limits: dict[str, tuple[float | None, float | None]] = {}
        for product, symbol in pairs:
            bar = self.market.bar_at(str(symbol), int(self.current_dt))
            if bar is None:
                continue
            bars[str(symbol)] = bar
            limits[str(symbol)] = self._limit_of(str(symbol), int(self.current_day), str(product))
        return bars, limits

    def _run_shadow(self) -> None:
        """影子账本在同一根开盘撮合并逐根检查止损（设计 §4.7）。"""
        pairs = list(self.shadow.pending_items()) + [
            (pos.product, pos.symbol) for pos in self.shadow.positions.values()
        ]
        if not pairs and not self.shadow.pending_exits:
            return
        bars, limits = self._shadow_market(pairs)
        session_open = {product: self._is_session_open(product, int(self.current_dt), int(self.current_day)) for product, _ in pairs}
        self.shadow.on_open(
            bars, limits=limits, session_open=session_open, dt=int(self.current_dt)
        )
        self.shadow.on_open_exits(bars, limits=limits, dt=int(self.current_dt))
        for product, pos in list(self.shadow.positions.items()):
            state = self.shadow.stops.positions.get(str(product))
            atr_now = (
                self._risk_atr_value(str(product), state.risk_period) if state is not None else None
            )
            t_bars = self._t_bars_for(state) if state is not None else None
            self.shadow.on_bar(
                product,
                bars.get(pos.symbol),
                limits.get(pos.symbol, (None, None)),
                dt=int(self.current_dt),
                atr_now=atr_now,
                t_bars=t_bars,
                next_trading_day=self._next_day(),
            )

    def _close_shadow_tail(self) -> None:
        """运行结束按最后已知收盘价结清影子仓位（设计 §4.7 恢复口径）。"""

        def price_of(symbol: str) -> float | None:
            bar = self.market.bar_at(str(symbol), int(self.current_dt))
            return None if bar is None else float(bar.close)

        self.shadow.close_remaining(price_of, dt=int(self.current_dt))

    def _finalize_stats(self) -> None:
        """汇总 sanity 所需的诊断数据（设计 §7.3 S1~S8）。"""
        self.stats["flatten_events"] = list(self.guard.flatten_events)
        self.stats["scale_usage"] = {name: dict(usage) for name, usage in self.portfolio.scale_usage.items()}
        self.stats["scale_usage_time"] = {
            name: dict(usage) for name, usage in (self.stats.get("scale_usage_time") or {}).items()
        }
        self.stats["shadow_trades"] = list(self.shadow.trades)
        self.stats["shadow_summary"] = self.shadow.summary()
        reasons: dict[str, int] = {}
        for record in self.portfolio.shadow:
            reasons[record.reason] = int(reasons.get(record.reason, 0)) + 1
        self.stats["reject_reasons"] = reasons
        self.stats["funnel"] = [
            {"day": int(day), "strategy": str(name), "counts": dict(counts)}
            for (day, name), counts in sorted(self.funnel.items())
        ]
        self.stats["max_data_day"] = max(
            (int(frame["trading_day"].max()) for frame in self._frames.values() if not frame.empty),
            default=0,
        )
        self.stats["coverage"] = self._coverage_stats()

    def _coverage_stats(self) -> dict:
        """覆盖率统计（设计 §7.3 S1）：已可交易（ACTIVE）品种在可交易区间内指标无效的连续交易日。

        只统计该品种在交易池中为 ACTIVE 的交易日：从未入池的近似无成交品种（例如只有零星
        K 线、流动性规则始终判 EXCLUDED 的品种）不参与该检查，避免把"品种不可交易"误报成
        "数据/指标缺陷"。`--no-universe` 运行没有交易池，按全部交易日统计。
        """
        out: dict[str, dict] = {}
        for product, frame in self._frames.items():
            if frame.empty:
                continue
            begin = max(int(self.trade_start or 0), int(self._warmup_day.get(product, 0) or 0))
            body = frame[frame["trading_day"].ge(begin)]
            if body.empty:
                continue
            active_days = None if self.no_universe else self._active_days.get(str(product), set())
            valid = body["atr"].notna() & body["vol_ratio"].notna()
            grouped = body.assign(valid=valid).groupby("trading_day", sort=True)
            run = 0
            worst = 0
            months: dict[str, dict] = {}
            for day, group in grouped:
                bars = int(len(group))
                good = int(group["valid"].sum())
                key = f"{int(day) // 10000}-{(int(day) // 100) % 100:02d}"
                bucket = months.setdefault(key, {"bars": 0, "valid": 0})
                bucket["bars"] += bars
                bucket["valid"] += good
                countable = active_days is None or int(day) in active_days
                if countable and bars > 0 and good == 0:
                    run += 1
                    worst = max(worst, run)
                else:
                    run = 0
            out[str(product)] = {
                "first": int(body["trading_day"].min()),
                "last": int(body["trading_day"].max()),
                "max_invalid_run": int(worst),
                "months": months,
            }
        return out

    def _step(self, dt: int) -> None:
        rows = self._timeline[dt]
        first_product, first_index = rows[0]
        day = int(self._frames[first_product]["trading_day"].iloc[first_index])
        if day != self.current_day:
            self._start_day(day)
        self.current_dt = int(dt)
        # 设计 §5.14：上一根盯市后的风控状态与连亏降档决定本根新信号的尺度（只影响新信号）。
        self._sync_scales()
        signals: list = []
        for product, index in rows:
            # 设计 §4.6「冷却期」：每根已结算 1H 递减该品种的冷却计数（在当根成交之前）
            self.stops.tick_cooldown(product)
            row = self._frames[product].iloc[index]
            contract = str(row["contract"])
            real_bar = self.market.bar_at(contract, int(dt))
            if real_bar is None:
                continue
            adj_bar = Bar(
                product=product,
                period="1h",
                datetime=int(dt),
                trading_day=int(row["trading_day"]),
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=int(row["volume"]),
                open_oi=int(row["open_oi"]),
                close_oi=int(row["close_oi"]),
                contract=contract,
            )
            self._last_bars[product] = real_bar
            limits = self._limit_of(contract, day, product)
            session_open = self._is_session_open(product, int(dt), day)
            self._maybe_execute_roll(product, day, contract, int(dt), real_bar, limits)
            self._translate_roll_entries(product, day, contract, int(dt))
            bars = {contract: real_bar}
            limit_map = {contract: limits}
            for item in self.broker.pending_intents():
                if item.product != product or item.symbol in bars:
                    continue
                extra = self.market.bar_at(item.symbol, int(dt))
                if extra is not None:
                    bars[item.symbol] = extra
                    limit_map[item.symbol] = self._limit_of(item.symbol, day, product)
            fills = self.broker.on_open(
                bars, session_open=session_open, limits=limit_map, dt=int(dt)
            )
            for fill in fills:
                self._apply_fill(fill)
            self._handle_roll_rejects()
            self._check_stop(product, real_bar, limits)
            signals.extend(self._settle(product, adj_bar))
        self._run_shadow()
        if self._trading():
            # 设计 §7.1「时序」：每根 1H 结算按收盘价盯市，回撤与状态迁移在该时刻判定，先于仲裁。
            self._mark()
            self._arbitrate(signals, rows)
        else:
            # 设计 §7.1：trade_start 之前信号在进入仲裁前丢弃并计入漏斗，不持仓、不计净值。
            self._drop_pre_trade(signals)

    def _start_day(self, day: int) -> None:
        if self.current_day:
            self._end_day()
        self.current_day = int(day)
        # 设计 §7.3 S1：记录当日可交易（ACTIVE）品种，供覆盖率统计区分"不可交易"与"数据缺陷"。
        for product, status in self._universe_for_day().items():
            if status == ACTIVE:
                self._active_days.setdefault(str(product), set()).add(int(day))
        self._apply_scale_plan(int(day))
        self.prev_equity = self.equity
        self.guard.on_new_day(self.prev_equity, trading_day=int(day))
        if self._trading() and self._is_month_first(int(day)):
            self.cash += MONTHLY_DEPOSIT
            self.guard.on_deposit(MONTHLY_DEPOSIT)
            self.equity += MONTHLY_DEPOSIT

    def _is_month_first(self, day: int) -> bool:
        """每月第一个交易日（开盘前入金 1,000 元，设计 §7.1「资金与交易池」）。"""
        try:
            previous = self.calendar.prev_trading_day(int(day))
        except ValueError:
            return True
        return previous // 100 != int(day) // 100

    def _end_day(self) -> None:
        """日终任务（设计 §7.1「时序」第 2 条）：节前处理、净值、交易池、换月判定。"""
        day = int(self.current_day)
        next_day = self._next_day()
        closed_days = natural_day_gap(day, next_day) - 1
        if self._trading() and closed_days >= int(self.cfg.settings.risk.holiday_min_closed_days):
            for product, pos in list(self.stops.positions.items()):
                if pos.phase != INITIAL:
                    continue
                bar = self._last_bars.get(product)
                if bar is None:
                    continue
                fill = self.broker.close_at_close(
                    Bar(**{**bar.__dict__, "product": product}),
                    product=product,
                    symbol=pos.symbol,
                    direction=pos.direction,
                    reason=EXIT_HOLIDAY,
                )
                self._finalize(pos, fill, EXIT_HOLIDAY)
        if self._trading():
            self._snapshot()
        self._run_day_end(day)
        self._update_universe(day)
        self._update_correlation(day)
        self._plan_rolls(day, next_day)

    def _run_day_end(self, day: int) -> None:
        """策略日终计算（设计 §5.1、§5.7、§5.9）：日终类输入只作用于下一交易日。

        `ctx.term()`、`ctx.regime()`、`ctx.adx_d()` 在 `on_day_end` 中返回包含交易日 d 的
        日终结果，策略把候选/排名写入自己的状态；这些状态在下一交易日的 `on_bar` 中使用。
        """
        self._term_today = self._compute_term(int(day)) if self._term_needed() else {}
        self._day_end_active = True
        try:
            for strategy in self.strategies.values():
                strategy.on_day_end(self.ctx, int(day))
        finally:
            self._day_end_active = False
        if self._term_today:
            next_day = self._next_day()
            for product, value in self._term_today.items():
                self._term_effective[(str(product), int(next_day))] = value

    def _term_needed(self) -> bool:
        """只有 I 或开启期限结构过滤的策略才需要每日计算 ry（设计 §5.8、§5.9）。"""
        for name in self.strategies:
            block = self.cfg.strategies.strategies.get(str(name))
            if block is None:
                continue
            if str(block.term_filter) != "off" or str(name) == "I":
                return True
        return False

    def _compute_term(self, day: int) -> dict[str, float | None]:
        """日终期限结构 ry（设计 §5.8、§5.9）：主力与次主力当日日线收盘价、流动性保护。

        与 `cta.data.term.term_ry` 同一口径，但用内存日线聚合（次主力选取复用
        `select_next_contract`，与任务 1 的 `next_main` 同一规则）。
        """
        ratio = float(self.cfg.strategies.term.min_next_volume_ratio)
        expiry = {name: self.market.expire_day(name) for name in self.market.contracts}
        out: dict[str, float | None] = {}
        for product in self.products:
            out[product] = None
            main = self._main_at(product, int(day))
            if not main:
                continue
            next_contract = select_next_contract(
                main,
                self._contracts_of(product),
                expiry.get,
                lambda contract: self._oi_at(contract, day),
            )
            if not next_contract:
                continue
            main_row = self.market.daily_row_at(main, int(day))
            next_row = self.market.daily_row_at(next_contract, int(day))
            if main_row is None or next_row is None:
                continue
            if not liquidity_ok(main_row["volume"], next_row["volume"], ratio):
                continue
            main_expiry = expiry.get(main)
            next_expiry = expiry.get(next_contract)
            if main_expiry is None or next_expiry is None:
                continue
            out[product] = annualized_roll_yield(
                main_row["close"], next_row["close"], expiry_days(main_expiry, next_expiry)
            )
        return out

    def _oi_at(self, contract: str, day: int) -> int | None:
        row = self.market.daily_row_at(str(contract), int(day))
        return None if row is None else int(row["close_oi"])

    def _next_day(self) -> int:
        try:
            return int(self.calendar.next_trading_day(int(self.current_day)))
        except ValueError:
            return int(self.current_day)

    def _is_session_open(self, product: str, dt: int, day: int) -> bool:
        """时段首根：21:00 / 09:00 / 13:30 开始的首根，或节假日后首根（设计 §7.1）。"""
        moment = from_ns(int(dt)).time()
        if moment in SESSION_OPEN_TIMES:
            return True
        if self._day_first.get(product, {}).get(int(day)) != int(dt):
            return False
        try:
            previous = int(self.calendar.prev_trading_day(int(day)))
        except ValueError:
            return False
        return natural_day_gap(previous, int(day)) - 1 >= 1

    # -- 成交与止损 -----------------------------------------------------------
    def _register(self, intent: OrderIntent, *, atr: float = 0.0) -> str:
        spec = self.market.spec(intent.symbol)
        if math.isfinite(float(spec.price_tick)) and math.isfinite(float(spec.multiplier)):
            self.broker.register_spec(spec)
        self._intents[str(intent.intent_id)] = (intent, float(atr))
        return self.broker.submit(intent, atr=float(atr))

    def _apply_fill(self, fill: Fill) -> None:
        intent, atr = self._intents.pop(str(fill.intent_id), (None, 0.0))
        if intent is None:
            return
        product = intent.product
        mult = float(self.market.spec(fill.symbol).multiplier)
        if fill.offset == "OPEN":
            pos = self.stops.positions.get(product)
            self.cash -= float(fill.commission)
            self._entry_fee[product] = self._entry_fee.get(product, 0.0) + float(fill.commission)
            if pos is not None and pos.phase == "ROLLING":
                old = self.roll_legs.pop(product, None)
                if old is not None:
                    self.stops.on_roll_filled(product, old, fill)
                self._update_roll_margin(product, fill)
                self.risk.on_fill(self.state, str(fill.intent_id), used_margin_delta=None)
                return
            meta = self._meta_for(product, fill.symbol, float(fill.price))
            self.stops.on_fill(
                intent,
                fill,
                atr_entry=atr,
                meta=meta,
                trading_day=int(fill.trading_day),
                strategy=str(intent.intent_id).split(":", 1)[0],
            )
            new_pos = self.stops.positions.get(product)
            strategy = self.strategies.get(new_pos.strategy) if new_pos is not None else None
            if new_pos is not None and strategy is not None:
                new_pos.scale = str(strategy.scale)
                if strategy.machine.can("IN_POSITION"):
                    strategy.machine.on_accepted()
            item = self.risk.on_fill(self.state, str(fill.intent_id), used_margin_delta=None)
            if item is not None:
                self.state.used_margin += float(item.margin)
            # 设计 §4.5 成交后核对：实际单手保证金 > L 时记录 margin_over_cap（不强制平仓）。
            actual_rate = self.cost.margin_rate(product, symbol=str(fill.symbol))
            actual_margin = float(fill.price) * mult * float(actual_rate)
            warning = self.risk.margin_over_cap(
                RiskContext(
                    state=self.state,
                    guard_state=self.guard.state,
                    equity_ref=self._equity_ref(),
                ),
                actual_margin,
            )
            if warning:
                self.stats.setdefault("margin_over_cap", []).append(
                    {"product": product, "symbol": str(fill.symbol), "warning": warning}
                )
            return
        pos = self.stops.positions.get(product)
        if pos is None:
            self.cash -= float(fill.commission)
            return
        if pos.phase == "ROLLING" and intent.reason == "ROLL":
            # 换月旧腿：结算已实现盈亏；持仓价格由 `on_roll_filled` 按两腿成交价差平移（设计 §6.2）
            self.cash -= float(fill.commission)
            self._entry_fee[product] = self._entry_fee.get(product, 0.0) + float(fill.commission)
            self.cash += pos.direction * (float(fill.price) - pos.entry_price) * mult
            self.roll_legs[product] = fill
            if product in self.roll_abort:
                # 新腿不成立（封板 / 风控复核失败 / 新合约无 K 线）→ 只平不开
                self.roll_abort.discard(product)
                self.roll_legs.pop(product, None)
                self.stops.abort_roll(product)
                self._finalize(pos, fill, EXIT_ROLL_ABORT)
            return
        self._finalize(pos, fill, intent.reason or EXIT_STRATEGY)

    def _check_stop(self, product: str, real_bar: Bar, limits: tuple[float | None, float | None]) -> None:
        """入场根起每根检查止损；开盘已越过止损按开盘价（设计 §7.1）。"""
        pos = self.stops.positions.get(product)
        if pos is None or pos.phase not in OPEN_PHASES:
            return
        bar = real_bar if pos.symbol == real_bar.contract else self.market.bar_at(pos.symbol, self.current_dt)
        if bar is None:
            return
        hit = bar.low <= pos.stop if pos.direction > 0 else bar.high >= pos.stop
        if not hit:
            return
        stop_limits = (
            limits
            if pos.symbol == real_bar.contract
            else self._limit_of(pos.symbol, self.current_day, product)
        )
        for item in self.broker.pending_intents():
            if item.product == product:
                self.broker.cancel(item.intent_id)
        fill = self.broker.stop_fill(
            bar,
            product=product,
            symbol=pos.symbol,
            direction=pos.direction,
            stop=pos.stop,
            limits=stop_limits,
        )
        if fill is None:
            self.stats["blocked_exits"] = int(self.stats["blocked_exits"]) + 1
            return
        self._finalize(pos, fill, EXIT_STOP)

    def _finalize(self, pos: PositionState, fill: Fill, reason: str) -> None:
        # 设计 §2.6：`exit_reason` 只取固定枚举，策略自定义原因归一为 STRATEGY
        known = {
            EXIT_STOP,
            "BREAKEVEN",
            "TRAIL",
            EXIT_TIME,
            EXIT_STRATEGY,
            EXIT_HOLIDAY,
            EXIT_GUARD,
            EXIT_ROLL_ABORT,
            "SIM_RESET",
        }
        reason = reason if reason in known else EXIT_STRATEGY
        mult = float(self.market.spec(fill.symbol).multiplier)
        gross = pos.direction * (float(fill.price) - pos.entry_price) * mult
        self.cash += gross - float(fill.commission)
        entry_fee = self._entry_fee.pop(pos.product, 0.0)
        pnl = gross - entry_fee - float(fill.commission)
        r_money = float(pos.r_money) if pos.r_money else 0.0
        r_multiple = pnl / r_money if r_money else 0.0
        mfe_r = self._r_of(pos, pos.mfe_price)
        mae_r = self._r_of(pos, pos.mae_price)
        gap = (
            float(fill.price) < float(pos.stop) - float(pos.r_price) - 1e-9
            if pos.direction > 0
            else float(fill.price) > float(pos.stop) + float(pos.r_price) + 1e-9
        )
        if gap:
            self.stats["gap_over_1r"] = int(self.stats["gap_over_1r"]) + 1
        self.trades.append(
            {
                "product": pos.product,
                "strategy": pos.strategy,
                "scale": pos.scale,
                "regime": self.regime_value(pos.product, 0.4) or "UNKNOWN",
                "symbol": str(fill.symbol),
                "direction": int(pos.direction),
                "entry_time": int(pos.entry_time),
                "entry_price": float(pos.entry_price),
                "exit_time": int(fill.trade_time),
                "exit_price": float(fill.price),
                "entry_trading_day": int(pos.entry_trading_day),
                "exit_trading_day": int(fill.trading_day),
                "bars_held": int(pos.bars_held),
                "exit_reason": str(reason),
                "pnl": float(pnl),
                "commission": float(entry_fee + float(fill.commission)),
                "r_money": float(r_money),
                "r_multiple": float(r_multiple),
                "mfe_r": float(mfe_r),
                "mae_r": float(mae_r),
                "gap_over_1r": bool(gap),
            }
        )
        self.risk.on_close(self.state, pos.product, cooldown=False)
        strategy = self.strategies.get(pos.strategy)
        self.stops.close(pos.product, reason)
        if strategy is not None:
            strategy.on_position_closed(pos)
            if strategy.machine.state == "IN_POSITION":
                strategy.machine.on_closed()
        self.guard.on_trade_result(pos.strategy, r_multiple)

    def _r_of(self, pos: PositionState, price: float) -> float:
        if pos.r_price <= 0:
            return 0.0
        return pos.direction * (float(price) - pos.entry_price) / float(pos.r_price)

    def _meta_for(self, product: str, symbol: str, price: float) -> ContractMeta:
        spec = self.market.spec(symbol)
        fee = self.cost.roundtrip_fee(product, float(price), float(spec.multiplier), symbol=symbol)
        return ContractMeta(
            price_tick=float(spec.price_tick),
            multiplier=float(spec.multiplier),
            roundtrip_fee=float(fee),
        )

    def _update_roll_margin(self, product: str, fill: Fill) -> None:
        """换月新腿成交后按新合约真实价格重算保证金占用（设计 §7.1「资金与交易池」、§6.2）。"""
        item = self.state.held.get(str(product))
        if item is None:
            return
        mult = float(self.market.spec(str(fill.symbol)).multiplier)
        rate = float(self.cost.margin_rate(str(product), symbol=str(fill.symbol)))
        new_margin = float(fill.price) * mult * rate
        delta = new_margin - float(item.margin)
        self.state.used_margin = max(0.0, float(self.state.used_margin) + delta)
        self.state.held[str(product)] = replace(item, margin=new_margin, symbol=str(fill.symbol))

    def _risk_atr_value(self, product: str, risk_period: str) -> float:
        """持仓风险标尺 ATR：`risk_period=h4` 用 H4 ATR(20)，否则用 1H ATR(20)（设计 §4.6）。"""
        return self.atr_value(str(product), "h4" if str(risk_period) == "h4" else "1h")

    def _h4_settled(self, product: str) -> bool:
        """当前 1H 结算是否同时是 H4 时段线的结算根（`available_from == current_dt`）。"""
        frame = self._period_frame(str(product), "h4")
        if frame is None or frame.empty:
            return False
        return int(self.current_dt) in set(frame["available_from"].astype("int64").to_numpy())

    def _settle(self, product: str, adj_bar: Bar) -> list:
        """结算时序（设计 §7.1「时序」第 1 条）：止损状态机 → 策略信号。"""
        pos = self.stops.positions.get(product)
        if pos is not None and pos.phase in OPEN_PHASES:
            real = self.market.bar_at(pos.symbol, self.current_dt)
            if real is not None:
                bar = Bar(
                    product=product,
                    period="1h",
                    datetime=real.datetime,
                    trading_day=real.trading_day,
                    open=real.open,
                    high=real.high,
                    low=real.low,
                    close=real.close,
                    volume=real.volume,
                    open_oi=real.open_oi,
                    close_oi=real.close_oi,
                    contract=real.contract,
                )
                reason = self.stops.on_bar_close(
                    bar,
                    self._risk_atr_value(product, pos.risk_period),
                    next_trading_day=self._next_day(),
                    t_bars=self._t_bars_for(pos),
                    atr_updated=(True if pos.risk_period != "h4" else self._h4_settled(product)),
                )
                if reason:
                    self._submit_exit(product, reason, pos, real)
                elif pos.phase in (BREAKEVEN, TRAILING):
                    # 设计 §4.5 第 10 条：保本后的持仓不再计入组合 Heat
                    self.risk.mark_breakeven(self.state, product)
        atr = self.atr_value(product, "1h")
        index = self._index_of.get(product, {}).get(int(self.current_dt), -1)
        if index >= 0 and atr == atr and atr > 0:
            amplitude = float(adj_bar.high) - float(adj_bar.low)
            if amplitude > float(self.cfg.settings.fuse.spike_atr) * float(atr):
                self._spike_block[product] = max(self._spike_block.get(product, -1), index + 1)
        blocked = index <= self._spike_block.get(product, -1)
        out: list = []
        gap = int(adj_bar.trading_day) in self._gap.get(product, set())
        self._flush_deferred_exit(product, adj_bar)
        for strategy in self.strategies.values():
            if not self._owns(strategy, product) or gap:
                continue
            produced = strategy.on_bar(self.ctx, adj_bar)
            for signal in produced:
                self.signals_log.append(
                    {
                        "strategy": str(signal.strategy),
                        "product": str(signal.product),
                        "bar_datetime": int(signal.bar_datetime),
                        "trading_day": int(adj_bar.trading_day),
                        "direction": int(signal.direction),
                        "kind": str(signal.kind),
                        "scale": str(getattr(signal, "scale", "")),
                    }
                )
            self._funnel_count(strategy.name, int(adj_bar.trading_day), str(strategy.machine.state), produced)
            for signal in produced:
                # 设计 §4.8 PRICE_SPIKE：本根及下一根只禁止开仓，平仓与止损不受限。
                if blocked and str(getattr(signal, "kind", "")) == ENTRY:
                    continue
                out.append(signal)
        return out

    def _flush_deferred_exit(self, product: str, bar: Bar) -> None:
        """执行平今规避延后的离场（设计 §4.6）：下一交易日首根 1H 结算时提交，不再复核条件。"""
        reason = self._deferred_exit.get(product)
        if not reason:
            return
        pos = self.stops.positions.get(product)
        if pos is None or pos.phase not in OPEN_PHASES:
            self._deferred_exit.pop(product, None)
            return
        day = int(bar.trading_day)
        if day <= int(pos.entry_trading_day):
            return
        if self._day_first.get(product, {}).get(day) != int(bar.datetime):
            return
        real = self.market.bar_at(pos.symbol, self.current_dt)
        if real is None:
            return
        self._deferred_exit.pop(product, None)
        self._submit_exit(product, reason, pos, real)

    def _submit_exit(self, product: str, reason: str, pos: PositionState, bar: Bar) -> None:
        if str(reason) in (EXIT_STRATEGY, EXIT_TIME) and int(pos.entry_trading_day) == int(self.current_day):
            # 平今规避（设计 §4.6）：当日开仓当日不主动平仓，延后到下一交易日首根 1H 结算。
            self._deferred_exit[product] = str(reason)
            return
        intent = OrderIntent(
            intent_id=f"{reason}:{product}:{bar.datetime}",
            product=product,
            symbol=pos.symbol,
            action="CLOSE",
            direction=int(pos.direction),
            ref_price=float(bar.close),
            stop_dist=0.0,
            strategy=pos.strategy,
            scale=pos.scale,
            risk_period=pos.risk_period,
            risk_atr=float(pos.entry_atr),
            ladder_step=None,
            reason=str(reason),
        )
        self._register(intent)

    def _t_bars_for(self, pos: PositionState) -> int | None:
        block = self.cfg.strategies.strategies.get(pos.strategy)
        if block is None:
            return None
        scale = pos.scale or block.scale or "normal"
        params = block.params.get(scale, {})
        value = params.get("T")
        return None if value is None else int(value)

    def _limit_of(self, symbol: str, day: int, product: str) -> tuple[float | None, float | None]:
        key = (str(symbol), int(day))
        if key not in self._limits:
            try:
                previous = int(self.calendar.prev_trading_day(int(day)))
            except ValueError:
                previous = 0
            close = None if previous == 0 else self.market.real_daily(str(symbol)).get(previous, {}).get("close")
            self._limits[key] = limit_prices(close, self.market.limit_pct(product))
        return self._limits[key]

    # -- 仲裁与风控 -----------------------------------------------------------
    def _arbitrate(self, signals: list, rows: list[tuple[str, int]]) -> None:
        """本结算时刻的批量仲裁（设计 §5.13、§7.2）。

        只为本批产生信号的品种计算行情与成本（设计 §7.2：保证金率按该品种当前上市合约反算）；
        数据齐全但与信号无关的品种（例如近乎无成交、快照没有 `margin` 的品种）不参与计算，
        否则一次信号就会因无关品种的成本数据缺失而中断整次运行（D-32）。
        信号品种自身缺少保证金率时按"校验失败即拒绝"处理（设计 §7.2），并记入影子账本。
        """
        if not signals:
            return
        # 平今规避（设计 §4.6）：策略 EXIT 若发生在开仓当日，延后到下一交易日首根 1H 结算执行。
        kept_signals: list = []
        for signal in signals:
            if str(getattr(signal, "kind", "")) == "EXIT":
                held = self.stops.positions.get(str(signal.product))
                if (
                    held is not None
                    and held.strategy == str(signal.strategy)
                    and int(held.entry_trading_day) == int(self.current_day)
                ):
                    self._deferred_exit[str(signal.product)] = str(
                        signal.reason or EXIT_STRATEGY
                    )
                    continue
            kept_signals.append(signal)
        signals = kept_signals
        needed = {str(getattr(signal, "product", "")) for signal in signals}
        symbols: dict[str, str] = {}
        facts: dict[str, OrderFacts] = {}
        adj_of: dict[str, float] = {}
        index_of: dict[str, int] = {}
        for product, index in rows:
            if product not in needed:
                continue
            row = self._frames[product].iloc[index]
            contract = str(row["contract"])
            symbols[product] = contract
            held = self.stops.positions.get(product)
            if held is not None and (held.phase in OPEN_PHASES or held.phase == "ROLLING"):
                symbols[product] = held.symbol  # 持仓合约优先（换月前仍按旧合约平仓，设计 §6.2）
            adj_of[product] = float(row["adj"])
            index_of[product] = int(index)
        missing: set[str] = set()
        for product in sorted({str(signal.product) for signal in signals if str(signal.kind) == ENTRY}):
            index = index_of.get(product)
            if index is None:
                continue
            row = self._frames[product].iloc[index]
            try:
                facts[product] = self._facts(product, str(row["contract"]), row)
            except ValueError:
                missing.add(product)
        if missing:
            kept: list = []
            for signal in signals:
                if str(signal.product) in missing and str(signal.kind) == ENTRY:
                    self.portfolio.reject(signal, f"{REJECT_RISK}:missing_margin")
                    continue
                kept.append(signal)
            signals = kept
            if not signals:
                return
        context = ArbitrationContext(
            state=self.state,
            symbols=symbols,
            facts=facts,
            universe=self._universe_for_day(),
            guard_state=self.guard.state,
            conditional=False,
            paused=not self.guard.allow_open(),
            strategy_allow_open={name: self._allow_open(name) for name in self.strategies},
            strategy_max_slots={name: self._max_slots(name) for name in self.strategies},
            overlay_max_products=self.cfg.settings.position.max_products_cap,
            fuse_blocked_products=frozenset(self._spike_products()),
            equity_ref=self._equity_ref(),
            correlation_pairs=self.correlation_pairs,
            strategy_cooldown=frozenset(self.stops.cooldown_pairs()),
        )
        self._shadow_signals(signals)
        recorded = len(self.portfolio.shadow)
        intents = self.portfolio.arbitrate(signals, context)
        self._shadow_rejections(signals, self.portfolio.shadow[recorded:], symbols, adj_of)
        for intent in intents:
            adj = adj_of.get(intent.product, 0.0)
            real = OrderIntent(
                intent_id=intent.intent_id,
                product=intent.product,
                symbol=intent.symbol,
                action=intent.action,
                direction=int(intent.direction),
                ref_price=float(intent.ref_price) - float(adj),
                stop_dist=float(intent.stop_dist),
                strategy=intent.strategy,
                scale=intent.scale,
                risk_period=intent.risk_period,
                risk_atr=float(intent.risk_atr),
                ladder_step=intent.ladder_step,
                reason=intent.reason,
            )
            self._register(real, atr=self.atr_value(intent.product, "1h"))

    def _shadow_signals(self, signals: Sequence) -> None:
        """影子仓位的离场信号（设计 §4.7、§5.10 第 4 条：反向信号不反手）。"""
        for signal in signals:
            kind = str(getattr(signal, "kind", ""))
            pos = self.shadow.position_of(str(signal.product))
            if pos is None:
                continue
            if kind == "EXIT" and int(signal.direction) == int(pos.direction):
                self.shadow.request_exit(str(signal.strategy), str(signal.product), int(signal.direction))
            elif kind == "ENTRY" and int(signal.direction) != int(pos.direction):
                self.shadow.request_exit(str(signal.strategy), str(signal.product), int(pos.direction))

    def _shadow_rejections(self, signals: Sequence, records: Sequence, symbols: Mapping[str, str], adj_of: Mapping[str, float]) -> None:
        """被风控拒绝 / 策略暂停 / WATCH / 守卫禁止开仓的 ENTRY 写入影子账本（设计 §4.7）。"""
        reasons = {str(record.signal_id): str(record.reason) for record in records}
        for signal in signals:
            if str(getattr(signal, "kind", "")) != "ENTRY":
                continue
            reason = reasons.get(str(signal.signal_id))
            if reason is None:
                continue
            allowed = reason.startswith("REJECT_RISK:") or (
                reason == "IGNORE_OTHER_OWNER" and not self._allow_open(signal.strategy)
            )
            if not allowed:
                continue
            product = str(signal.product)
            held = self.stops.positions.get(product)
            if (held is not None and held.phase in OPEN_PHASES) or product in self.state.pending_products:
                continue
            symbol = str(symbols.get(product, ""))
            stop_dist = float(signal.stop_dist or 0.0)
            if not symbol or not math.isfinite(stop_dist) or stop_dist <= 0.0:
                continue
            self.shadow.submit(
                strategy=str(signal.strategy),
                product=product,
                symbol=symbol,
                direction=int(signal.direction),
                ref_price=float(signal.ref_price) - float(adj_of.get(product, 0.0)),
                stop_dist=stop_dist,
                atr=float(signal.atr),
                bar_datetime=int(signal.bar_datetime),
                reason=reason,
                risk_period=str(signal.risk_period),
                scale=str(signal.scale),
                ladder_step=signal.ladder_step,
            )

    def _facts(self, product: str, contract: str, row) -> OrderFacts:
        spec = self.market.spec(contract)
        price = float(row["close"]) - float(row["adj"])
        mult = float(spec.multiplier)
        # 设计 §7.2：保证金率由快照的 margin /（快照 pre_settlement × 乘数）+ margin_add 反算，
        # 不得用回测当时的成交价代替 pre_settlement（那会把历史价差混进保证金率）。
        rate = self.cost.margin_rate(product, symbol=contract)
        atr = self.atr_value(product, "1h")
        up, down = self._limit_of(contract, self.current_day, product)
        distance = None
        if up is not None and down is not None and atr == atr and atr > 0:
            distance = min(float(up) - price, price - float(down)) / float(atr)
        fees = [
            self.cost.commission(product, price, mult, offset, symbol=contract).commission
            for offset in ("OPEN", "CLOSE", "CLOSETODAY")
        ]
        closed_days = natural_day_gap(self.current_day, self._next_day()) - 1
        return OrderFacts(
            product=product,
            direction=0,
            price=float(price),
            stop_dist=0.0,
            atr_1h=float(atr),
            price_tick=float(spec.price_tick),
            multiplier=mult,
            margin_est=float(price * mult * rate),
            open_fee=float(fees[0]),
            close_fee=float(fees[1]),
            close_today_fee=float(fees[2]),
            in_session=True,
            limit_distance_atr=distance,
            roll_blocked=self._roll_blocked(product),
            holiday_blocked=closed_days >= int(self.cfg.settings.risk.holiday_min_closed_days),
        )

    def _allow_open(self, name: str) -> bool:
        block = self.cfg.strategies.strategies.get(name)
        allowed = True if block is None or block.allow_open is None else bool(block.allow_open)
        return allowed and self.guard.strategy_allowed(name)

    def _max_slots(self, name: str) -> int:
        block = self.cfg.strategies.strategies.get(name)
        return 1 if block is None or block.max_slots is None else int(block.max_slots)

    def _spike_products(self) -> set[str]:
        index = None
        blocked: set[str] = set()
        for product, mapping in self._index_of.items():
            index = mapping.get(int(self.current_dt))
            if index is not None and index <= self._spike_block.get(product, -1):
                blocked.add(product)
            # 设计 01-data §3.7：可疑跳变当日禁止该品种开仓
            if int(self.current_day) in self._jump.get(product, set()):
                blocked.add(product)
        del index
        return blocked

    def _universe_for_day(self) -> dict[str, str]:
        if self.no_universe:
            return {product: ACTIVE for product in self.products}
        return dict(self.universe_status)

    def _roll_blocked(self, product: str) -> bool:
        return bool(self._roll_block.get(product, False))

    # -- 资金、交易池与换月 ---------------------------------------------------
    def _equity(self) -> float:
        value = float(self.cash)
        for pos in self.stops.positions.values():
            if pos.phase not in OPEN_PHASES:
                continue
            bar = self.market.bar_at(pos.symbol, self.current_dt)
            price = pos.entry_price if bar is None else float(bar.close)
            value += pos.direction * (price - pos.entry_price) * float(self.market.spec(pos.symbol).multiplier)
        return float(value)

    def _mark(self) -> None:
        equity = self._equity()
        self.equity = equity
        self.state.equity = equity
        self.state.available = equity - float(self.state.used_margin) - float(self.state.pending_margin)
        self.guard.on_equity(equity, available=self.state.available)
        self.guard.on_risk_ratio(self.state.used_margin / equity if equity > 0 else 0.0)
        if self.guard.state == FLATTEN:
            for product, pos in list(self.stops.positions.items()):
                if pos.phase in OPEN_PHASES and not self.broker.has_pending(product):
                    bar = self.market.bar_at(pos.symbol, self.current_dt)
                    self._register(
                        OrderIntent(
                            intent_id=f"GUARD:{product}:{self.current_dt}",
                            product=product,
                            symbol=pos.symbol,
                            action="CLOSE",
                            direction=int(pos.direction),
                            ref_price=float(pos.entry_price if bar is None else bar.close),
                            stop_dist=0.0,
                            strategy=pos.strategy,
                            scale=pos.scale,
                            risk_period=pos.risk_period,
                            risk_atr=float(pos.entry_atr),
                            ladder_step=None,
                            reason=EXIT_GUARD,
                        )
                    )
            # 设计 §4.7：FLATTEN 的全部平仓完成后进入 LOCKED，`bt_lock_days` 后模拟人工复位。
            # 无持仓（或平仓已成交）且无挂单时立即完成迁移；否则回测会在一次回撤后永久停止开仓。
            still_open = any(
                pos.phase in OPEN_PHASES for pos in self.stops.positions.values()
            )
            if not still_open and not self.broker.pending_intents():
                self.guard.on_flat_done()

    def _trading_days_of(self, product: str) -> list[int]:
        """该品种在事件时间线中的交易日（升序，供规则 7 的回看窗口使用）。"""
        key = str(product)
        cached = self._day_list.get(key)
        if cached is None:
            frame = self._frames.get(key)
            cached = [] if frame is None else sorted({int(value) for value in frame["trading_day"]})
            self._day_list[key] = cached
        return cached

    def _equity_ref(self) -> float:
        """`E_ref` = `AccountGuard` 最近一次日终计算值（设计 §4.4；回测与实盘同一口径）。"""
        return float(self.guard.equity_ref())

    def _snapshot(self) -> None:
        equity = self._equity()
        self.equity = equity
        self.guard.on_day_close(equity, trading_day=int(self.current_day))
        nav = equity / self.guard.units if self.guard.units > 0 else 0.0
        margin = float(self.state.used_margin) + float(self.state.pending_margin)
        positions = len(self.state.held)
        self.equity_daily.append(
            {
                "trading_day": int(self.current_day),
                "equity": float(equity),
                "nav": float(nav),
                "units": float(self.guard.units),
                "peak_nav": float(self.guard.peak_nav),
                "dd": float(self.guard.dd),
                "margin": float(margin),
                "positions": int(positions),
                # 设计 §7.3 S4：状态机停滞检查读取每日风控状态与策略暂停集合。
                "guard_state": str(self.guard.state),
                "paused": sorted(self.guard.strategy_paused),
                "shadow_trades": int(len(self.shadow.trades)),
                "active": int(len(self.active_products_value())),
            }
        )
        self.stats["margin_sum"] = float(self.stats["margin_sum"]) + margin
        self.stats["margin_peak"] = max(float(self.stats["margin_peak"]), margin)
        self.stats["margin_days"] = int(self.stats["margin_days"]) + 1
        self.stats["positions_sum"] = int(self.stats["positions_sum"]) + positions
        # 设计 §5.14、§7.3：各策略实际使用尺度的时间占比（逐交易日累计）。
        usage = self.stats.setdefault("scale_usage_time", {})
        for name in self.strategies:
            scale = self._scale_for(name)
            bucket = usage.setdefault(str(name), {})
            bucket[scale] = int(bucket.get(scale, 0)) + 1

    def _scale_for(self, name: str) -> str:
        """该策略当日实际使用的尺度（已含 CAUTION / 连亏降档的强制收紧，设计 §5.14）。"""
        strategy = self.strategies.get(str(name))
        if strategy is not None:
            return str(strategy.scale)
        block = self.cfg.strategies.strategies.get(name)
        return "normal" if block is None or block.scale is None else str(block.scale)

    def _update_universe(self, day: int) -> None:
        """日终重算交易池，作用于下一交易日（设计 §4.2、§7.1「资金与交易池」）。

        D-64：逐日规则改用缓存好的 numpy 视图（`Market.daily_arrays` / `splice_day_bounds`），
        不再每天为每个品种重建整表切片；判定结果与旧实现逐项相同。
        """
        if self.no_universe:
            return
        margin_source = self._margin_source
        status: dict[str, str] = {}
        decisions: dict[str, object] = {}
        lock_days: dict[str, int] = dict(self._lock_days)
        rules = self.cfg.universe.rules
        liq_days = int(rules.liq_window_days)
        clean_days = int(rules.data_clean_days)
        for product in self.products:
            frame = self.market.daily(product)
            if frame.empty:
                continue
            day_values, close_values, oi_values, volume_values, contract_values = self.market.daily_arrays(product)
            position = int(np.searchsorted(day_values, int(day), side="right")) - 1
            if position < 0:
                continue
            contract = str(contract_values[position])
            spec = self.market.spec(contract)
            price = float(close_values[position])
            start = max(0, position - liq_days + 1)
            recent_volumes = volume_values[start : position + 1]
            locked = self.market.locked_recent(
                product, int(day), int(rules.limit_lock_lookback_days), float(rules.limit_lock_tol_ticks)
            )
            lock_days[product] = next_lock_exclude_days(
                locked, lock_days.get(product, 0), int(rules.limit_lock_exclude_days)
            )
            # 设计 §4.2 规则 7：近 data_clean_days 个交易日无缺口、无可疑跳变。
            trading_days = self._trading_days_of(product)
            cut = bisect_right(trading_days, int(day))
            window = trading_days[max(0, cut - clean_days) : cut]
            data_clean = not any(
                int(value) in self._gap.get(product, set()) or int(value) in self._jump.get(product, set())
                for value in window
            )
            snap = DailySnapshot(
                product=product,
                main_contract=contract,
                expire_day=self.market.expire_day(contract),
                daily_volumes=tuple(float(value) for value in recent_volumes),
                last_close_oi=float(oi_values[position]),
                atr_1h=self._atr_at(product, int(day)),
                price_tick=float(spec.price_tick),
                multiplier=float(spec.multiplier),
                roundtrip_fee=self.cost.roundtrip_fee(product, price, spec.multiplier, symbol=contract),
                open_min_limit=1,
                open_min_market=1,
                data_clean=data_clean,
                lock_exclude_days=int(lock_days[product]),
                price=price,
                exchange=str(self.cfg.universe.products[product].exchange),
                # 规则 10：预热完成与 trade_start 无关（设计 §7.1、§4.2）。
                warmed=bool(int(day) >= int(self._warmup_day.get(product, 99999999))),
            )
            decision = evaluate_snapshot(
                snap, self.cfg, margin_source, int(day), equity_ref=self._equity_ref(),
                # 设计 §4.2 规则 2：已在池品种（前一日 ACTIVE/WATCH）按 1.15L 连续
                # `pool_exit_days` 日出池，回测与实盘同一口径（滞回保持交易池与 E 排名连续）。
                prev_status=self.universe_status.get(product),
                prev_exit_days=(
                    0
                    if self.universe_decision.get(product) is None
                    else int(getattr(self.universe_decision.get(product), "exit_days", 0))
                ),
            )
            status[product] = decision.status
            decisions[product] = decision
        self._lock_days = lock_days
        self.universe_status = status
        self.universe_decision = decisions
        self.universe_history[int(day)] = dict(status)
        for product in self.products:
            self._roll_block[product] = self._compute_roll_block(product, int(day))

    def _update_correlation(self, day: int) -> None:
        """月度相关对复核（设计 §4.3、§7.1 时序第 2 条）：月末计算，作用于之后的交易日。

        用复权日线收盘价的日收益（换月价差已由加法复权消除），窗口 `[correlation].window_days`，
        阈值 `pair_threshold`；只做两两限制、不做传递合并（P14）。
        """
        next_day = self._next_day()
        if int(next_day) // 100 == int(day) // 100:
            return
        window = int(self.cfg.universe.correlation.window_days)
        threshold = float(self.cfg.universe.correlation.pair_threshold)
        returns: dict[str, pd.Series] = {}
        for product in self.products:
            frame = self._frames.get(product)
            if frame is None or frame.empty:
                continue
            daily = self._daily_adjusted(product, frame)
            if daily.empty:
                continue
            usable = daily[daily.index <= int(day)].tail(window + 1)
            if len(usable) < 3:
                continue
            series = usable["close"].astype(float).pct_change().dropna()
            if len(series) >= 2:
                returns[product] = series
        if len(returns) < 2:
            self.correlation_pairs = frozenset()
            self.stats["correlation_pairs"] = 0
            return
        frame = pd.DataFrame(returns)
        self.correlation_pairs = correlation_pairs(frame, window=window, threshold=threshold)
        self.stats["correlation_pairs"] = len(self.correlation_pairs)
        self.stats["correlation_day"] = int(day)

    def _atr_at(self, product: str, day: int) -> float:
        days, atr = self._atr_arrays(product)
        if days.size == 0:
            return math.nan
        index = int(np.searchsorted(days, int(day), side="right")) - 1
        if index < 0:
            return math.nan
        return float(atr[index])

    def _atr_arrays(self, product: str) -> tuple[np.ndarray, np.ndarray]:
        """品种 1H 序列的 `(trading_day, atr)` numpy 视图（D-64：逐日规则不再整表筛选）。"""
        key = str(product)
        cached = self._atr_cache.get(key)
        if cached is None:
            frame = self._frames.get(key)
            if frame is None or frame.empty:
                cached = (np.empty(0, dtype=np.int64), np.empty(0, dtype=float))
            else:
                cached = (
                    frame["trading_day"].astype("int64").to_numpy(),
                    frame["atr"].astype(float).to_numpy(),
                )
            self._atr_cache[key] = cached
        return cached

    def _compute_roll_block(self, product: str, day: int) -> bool:
        """规则 13：换月窗口内不在旧合约开仓（设计 §4.5 第 13 条）。

        次主力 = 到期晚于当前主力、前一交易日 `close_oi` 最大的合约（与 §4.5 第 13 条、
        §5.8 次主力同一规则）。其前一交易日 `close_oi` ≥ `roll_block_oi_ratio` × 当前主力时，
        不在当前主力开仓——不附加"距离换月若干日"的额外条件，否则会在 OI 已交叉但换月表尚未
        切换的区间继续开旧合约。
        """
        main = self._main_at(product, int(day))
        if not main:
            return False
        try:
            previous = int(self.calendar.prev_trading_day(int(day)))
        except ValueError:
            return False
        oi_current = self._oi_close(main, previous)
        if not oi_current:
            return False
        next_contract = select_next_contract(
            main,
            self._contracts_of(product),
            self.market.expire_day,
            lambda contract: self._oi_close(contract, previous),
        )
        if not next_contract:
            return False
        oi_next = self._oi_close(next_contract, previous) or 0
        ratio = float(self.cfg.settings.risk.roll_block_oi_ratio)
        return bool(oi_next >= ratio * float(oi_current))

    def _oi_close(self, contract: str, day: int) -> int | None:
        """具体合约某交易日日线 `close_oi`（优先读 1d 小文件，缺失时由 1h 聚合；设计 §4.5 第 13 条）。"""
        table = self._oi_tables.get(str(contract))
        if table is None:
            frame = self.market.roll.raw_series(str(contract), "1d", self.data_end)
            if frame.empty:
                row = self.market.real_daily(str(contract)).get(int(day))
                return None if row is None else int(row["close_oi"])
            table = {
                int(key): int(value)
                for key, value in zip(
                    frame["trading_day"].astype("int64"), frame["close_oi"].astype("int64")
                )
            }
            self._oi_tables[str(contract)] = table
        return table.get(int(day))

    def _contracts_of(self, product: str) -> tuple[str, ...]:
        """该品种本地库中可用的全部具体合约（设计 §3.2 次主力候选，含未进入主连序列的合约）。"""
        key = str(product)
        cached = self._contracts_cache.get(key)
        if cached is not None:
            return cached
        names: set[str] = set()
        frame = self.market.daily(product)
        if not frame.empty:
            names |= {str(name) for name in frame["contract"].unique() if str(name)}
        for symbol in self.market.contracts:
            name = str(symbol)
            if "@" in name or product_of(name) != key:
                continue
            if (
                self.store.kline_path(name, "1d").is_file()
                or self.store.kline_path(name, "1h").is_file()
            ):
                names.add(name)
        out = tuple(sorted(names))
        self._contracts_cache[key] = out
        return out

    def _main_at(self, product: str, day: int) -> str:
        days, contracts = self._roll_arrays(product)
        if days.size == 0:
            return ""
        index = int(np.searchsorted(days, int(day), side="right")) - 1
        if index < 0:
            index = 0
        return str(contracts[index])

    def _roll_arrays(self, product: str) -> tuple[np.ndarray, np.ndarray]:
        """换月表的 `(trading_day, contract)` numpy 视图（D-64）。"""
        key = str(product)
        cached = self._roll_arrays_cache.get(key)
        if cached is None:
            rolls = self.market.roll.rolls(key, self.data_end)
            if rolls.empty:
                cached = (np.empty(0, dtype=np.int64), np.empty(0, dtype=object))
            else:
                cached = (
                    rolls["trading_day"].astype("int64").to_numpy(),
                    rolls["contract"].astype(str).to_numpy(),
                )
            self._roll_arrays_cache[key] = cached
        return cached

    def _plan_rolls(self, day: int, next_day: int) -> None:
        """日终换月判定（设计 §6.2、§7.1「换月」）：与实盘共用 `roll_plan`。"""
        del next_day
        config = RollConfig(
            oi_ratio=float(self.cfg.settings.roll.oi_ratio),
            confirm_days=int(self.cfg.settings.roll.confirm_days),
        )
        for product, pos in list(self.stops.positions.items()):
            if pos.phase not in OPEN_PHASES:
                continue
            main = self._main_at(product, int(day))
            if not main:
                continue
            plan = roll_plan(
                product,
                int(day),
                pos.symbol,
                main,
                self._daily_oi,
                self._forced_day(pos.symbol),
                config,
                prev_day=self.calendar.prev_trading_day,
                next_day=self.calendar.next_trading_day,
                candidates=self._contracts_of(product),
                expiry=self.market.expire_day,
            )
            if plan is not None:
                self.pending_rolls[product] = plan

    def _daily_oi(self, contract: str, day: int) -> int | None:
        row = self.market.real_daily(contract).get(int(day))
        return None if row is None else int(row["close_oi"])

    def _forced_day(self, symbol: str) -> int:
        """强制换月期限：交割月前一个月倒数第 (`forced_offset_days` + `broker_extra_days`) 个交易日。"""
        expiry = self.market.expire_day(symbol)
        if expiry is None:
            return 99999999
        offset = int(self.cfg.settings.roll.forced_offset_days) + int(self.cfg.settings.roll.broker_extra_days)
        first_of_month = (expiry // 100) * 100 + 1
        try:
            month_end = int(self.calendar.prev_trading_day(first_of_month))
        except ValueError:
            return 99999999
        month_start = (month_end // 100) * 100 + 1
        days = self.calendar.trading_days_between(month_start, month_end)
        if not days:
            return 99999999
        return int(days[max(0, len(days) - 1 - offset)])

    def _maybe_execute_roll(
        self,
        product: str,
        day: int,
        contract: str,
        dt: int,
        real_bar: Bar,
        limits: tuple[float | None, float | None],
    ) -> None:
        """换月执行：日盘第二根 1H 开盘，先平旧后开新（设计 §7.1「换月」）。"""
        del contract, limits
        plan = self.pending_rolls.get(product)
        if plan is None or int(plan.execute_day) != int(day):
            return
        if self._day_second.get(product, {}).get(int(day)) != int(dt):
            return
        self.pending_rolls.pop(product, None)
        pos = self.stops.positions.get(product)
        if pos is None or pos.phase not in OPEN_PHASES:
            return
        new_symbol = str(plan.new)
        new_bar = self.market.bar_at(new_symbol, int(dt))
        self.stops.start_roll(plan)
        self._register(
            OrderIntent(
                intent_id=f"ROLL:{product}:{day}:old",
                product=product,
                symbol=pos.symbol,
                action="CLOSE",
                direction=int(pos.direction),
                ref_price=float(real_bar.close),
                stop_dist=0.0,
                strategy=pos.strategy,
                scale=pos.scale,
                risk_period=pos.risk_period,
                risk_atr=float(pos.entry_atr),
                ladder_step=None,
                reason="ROLL",
            )
        )
        if new_bar is None:
            self.roll_abort.add(product)
            return
        spec = self.market.spec(new_symbol)
        price = float(new_bar.open)
        rate = self.cost.margin_rate(product, symbol=new_symbol)
        margin = price * spec.multiplier * rate
        slip = float(self.cfg.costs.default.slip_stop_ticks)
        fee = self.cost.roundtrip_fee(product, price, spec.multiplier, symbol=new_symbol)
        risk_money = (float(pos.r_price) + slip * spec.price_tick) * spec.multiplier + fee
        r_max = self.risk.r_max(RiskContext(state=self.state, guard_state=self.guard.state))
        per_lot_cap = float(self._equity_ref()) * float(self.cfg.settings.risk.per_lot_margin_pct)
        if margin > per_lot_cap or risk_money > r_max:
            self.roll_abort.add(product)  # 风控复核失败 → 只平不开（ROLL_ABORT）
            return
        self._register(
            OrderIntent(
                intent_id=f"ROLL:{product}:{day}:new",
                product=product,
                symbol=new_symbol,
                action="OPEN",
                direction=int(pos.direction),
                ref_price=price,
                stop_dist=float(pos.r_price),
                strategy=pos.strategy,
                scale=pos.scale,
                risk_period=pos.risk_period,
                risk_atr=float(pos.entry_atr),
                ladder_step=pos.ladder_step,
                reason="ROLL",
            )
        )

    def _translate_roll_entries(self, product: str, day: int, contract: str, dt: int) -> None:
        """换月边界：信号在旧合约、执行根已换到新主力时按 gap 换算后重新排队（设计 §6.1、§7.1 P6）。

        只处理尚未成交的 `OPEN` 意图（新开仓一律使用当时的 `underlying_symbol`）；持仓的平仓意图
        仍按旧合约执行（设计 §6.2）。换算函数与实盘共用 `cta.data.roll.shift_price_across_roll`。
        """
        if self.market.bar_at(contract, int(dt)) is None:
            return
        for intent in list(self.broker.pending_intents()):
            if intent.product != product or intent.action != "OPEN":
                continue
            if str(intent.symbol) == str(contract) or str(intent.reason) == "ROLL":
                continue
            stored = self._intents.get(str(intent.intent_id))
            atr = 0.0 if stored is None else float(stored[1])
            gap = self.market.roll.gap_between(str(intent.symbol), str(contract), int(day))
            self.broker.cancel(str(intent.intent_id))
            intent.symbol = str(contract)
            intent.ref_price = shift_price_across_roll(float(intent.ref_price), gap)
            self.broker.register_spec(self.market.spec(contract))
            self._intents[str(intent.intent_id)] = (intent, atr)
            self.broker.submit(intent, atr=atr)
            self.stats["roll_ref_shift"] = int(self.stats.get("roll_ref_shift", 0)) + 1

    def _handle_roll_rejects(self) -> None:
        """委托被放弃的处理：换月新腿 → ROLL_ABORT；开仓放弃 → 释放风控占用（设计 §7.1）。"""
        for item in list(self.broker.abandons):
            intent_id = str(item.get("intent_id", ""))
            if not (intent_id.startswith("ROLL:") and intent_id.endswith(":new")):
                self._release_abandoned(intent_id)
                continue
            product = intent_id.split(":")[1]
            self._intents.pop(intent_id, None)
            pos = self.stops.positions.get(product)
            if pos is None:
                continue
            old = self.roll_legs.pop(product, None)
            self.roll_abort.discard(product)
            self.stops.abort_roll(product)
            if old is not None:
                self._finalize(pos, old, EXIT_ROLL_ABORT)
        self.broker.abandons.clear()
        self.broker.rejects.clear()

    def _release_abandoned(self, intent_id: str) -> None:
        """开仓被放弃（跳空 / 贴板 / 封板 / 无 K 线）→ 释放 pending 的槽位、保证金与 Heat。

        设计 §4.5 第 3 条：品种在途订单占用必须归还；否则该品种当日之后永久无法开仓，
        组合 Heat 与策略槽位也会被幽灵占用。
        """
        stored = self._intents.pop(str(intent_id), None)
        if stored is None:
            return
        self.risk.release(self.state, str(intent_id))
        self.stats["entry_abandon"] = int(self.stats["entry_abandon"]) + 1


def run_backtest(
    cfg: Config,
    store: KlineStore,
    strategies: Sequence[Strategy],
    *,
    cost: CostModel,
    data_end: int,
    history_start: int | None = None,
    trade_start: int | None = None,
    data_start: int | None = None,
    no_universe: bool = False,
    capital: float = 30000.0,
    calendar: TradingCalendar | None = None,
    products: Sequence[str] | None = None,
    scale_plan: Mapping[int, str] | None = None,
    roll: RollMap | None = None,
) -> BacktestResult:
    """构造引擎并运行一次回测（设计 §7.1）。`data_start` 为第一代参数名，等价于 `trade_start`。

    `roll` 为可选的共享 `RollMap`：一次 Walk-Forward 的多个 run 传入同一实例时，具体合约 CSV 只读一次
    （D-59，设计 §7.4 第 2 条）；不传时每次运行独立缓存，结果完全相同。
    """
    engine = BacktestEngine(
        cfg,
        store,
        strategies,
        cost=cost,
        data_end=data_end,
        history_start=history_start,
        trade_start=trade_start,
        data_start=data_start,
        no_universe=no_universe,
        capital=capital,
        calendar=calendar,
        products=products,
        scale_plan=scale_plan,
        roll=roll,
    )
    return engine.run()















