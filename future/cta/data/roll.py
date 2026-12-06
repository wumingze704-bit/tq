"""换月表、加法前复权序列与持仓换月计划（RollMap、roll_plan）。

设计 §3.5 换月表与前复权序列、§6.2 主力自动换月、§7.1「换月」。前复权只用 `trading_day ≤ E` 的换月记录，
E 之前最新一段保持真实价格（§3.5 第 8 条）；价格域划分见 §3.5 第 7 条。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable, Sequence

import numpy as np
import pandas as pd

from cta.data.store import ADJUSTED_COLUMNS, BAR_COLUMNS, KlineStore, empty_frame
from cta.models import RollEvent, RollPlan

#: 具体合约拼接序列的列（设计 §3.5 第 4 条：真实价格 + 所属合约）。
SPLICED_COLUMNS: tuple[str, ...] = BAR_COLUMNS + ("contract",)

#: 换月表与 `KQ.m` 拼接日核对时允许的价差（跳）。
ROLL_ALIGN_TOLERANCE_TICKS = 2.0

#: 设计 §3.5 第 3 条：换月价差优先在同成交根的最近 N 个交易日内查找。
GAP_SEARCH_DAYS = 5


@dataclass(frozen=True)
class RollConfig:
    """换月判定参数（设计 §6.2，来自 settings.toml [roll]）。"""

    oi_ratio: float
    confirm_days: int


def exchange_of(contract: str) -> str:
    """具体合约代码 → 交易所前缀（`"CZCE.FG509"` → `"CZCE"`）。"""
    head, _, _ = str(contract).partition(".")
    if not head:
        raise ValueError(f"合约代码非法：{contract!r}")
    return head


def main_symbol(product: str, exchange: str) -> str:
    """主连代码（设计 §3.2）：只能看不能下单（规则页 K6）。"""
    return f"KQ.m@{exchange}.{product}"


def index_symbol(product: str, exchange: str) -> str:
    """指数代码（设计 §3.5 第 6 条复权校验用）。"""
    return f"KQ.i@{exchange}.{product}"



class RollMap:
    """换月表与前复权序列（设计 §3.5、§3.9）。复权一律由原始数据重算，不读 `adjusted/` 缓存。"""

    def __init__(
        self,
        store: KlineStore,
        exchange: str | None = None,
        cache_size: int = 64,
        read_end: int | None = None,
    ) -> None:
        self.store = store
        self._exchange = exchange
        # D-60：原始 K 线缓存的数据读取上限（YYYYMMDD）。回测/研究运行时传入本次运行的 `data_end`
        # （一次 Walk-Forward 传最后一折样本外终点），保证 `store.load` 不读取越过 `data_end` 的
        # 原始行（设计 01-data.md §3.5 第 8 条、05-backtest-rollout.md §7.3 S6、规则页 Q2）。
        # 为 None 时不设上限（仅供离线同步/查看使用，不进入回测与研究路径）。
        self._read_end = None if read_end is None else int(read_end)
        # 设计 §3.5：换月价差与拼接会反复读取同一具体合约；全池研究运行必须缓存，
        # 否则每个换月重复读 CSV，单次运行不可完成（D-31）。
        # D-59：缓存的是**全量**合约序列（键不含 end），`end` 只在切片处生效——
        # 一次 Walk-Forward 的 36 个样本内 run 与样本外 run 共用同一个 RollMap 时，
        # 每个具体合约 CSV 只读一次（设计 §7.4 第 2 条）。
        self._cache_size = max(1, int(cache_size))
        # D-64：具体合约序列的缓存必须覆盖全池合约（77 品种 × 数十合约），否则 64 条上限会让
        # `_series` 逐日抖动、反复重读 CSV（实测一个月窗口读盘 27,123 次、占 90 s 中的 83 s）。
        self._series_cache_size = max(self._cache_size, 4096)
        #: 拼接与换月价差按 (品种, 周期, end) 缓存：只构造 `trading_day ≤ end` 的结果（设计 01-data.md §3.5 第 8 条），
        #: 一次 wf 的 3 个尺度共用同一 end，命中同一份结果。
        self._frame_cache_size = max(self._cache_size, 512)
        self._rolls_cache: dict[str, pd.DataFrame] = {}
        self._traded_cache: dict[tuple[str, str], pd.DataFrame] = {}
        self._series_cache: dict[tuple[str, str], pd.DataFrame] = {}
        self._spliced_cache: dict[tuple[str, str, int | None], pd.DataFrame] = {}
        self._gap_events_cache: dict[tuple[str, str, int | None], list[dict[str, Any]]] = {}

    def _remember(self, cache: dict, key, value, limit: int | None = None) -> None:
        size = self._cache_size if limit is None else max(1, int(limit))
        if len(cache) >= size and key not in cache:
            cache.pop(next(iter(cache)))
        cache[key] = value

    @staticmethod
    def _slice_end(frame: pd.DataFrame, end: int | None) -> pd.DataFrame:
        """只保留 `trading_day ≤ end` 的行（设计 §3.5 第 8 条、§3.9 研究边界）。"""
        if frame is None or frame.empty or end is None:
            return frame
        return frame.loc[frame["trading_day"].le(int(end))].reset_index(drop=True)

    def _series(self, contract: str, period: str) -> pd.DataFrame:
        """具体合约 K 线（按 (合约, 周期) 缓存，读取上限 `read_end`；D-59/D-60）。"""
        key = (str(contract), str(period))
        frame = self._series_cache.get(key)
        if frame is None:
            # D-60：加载时即截止在 `read_end`，绝不让 `trading_day > data_end` 的原始行进入内存。
            frame = self.store.load(contract, period, end=self._read_end)
            # D-64：序列缓存按全池合约数设置上限，不再因 64 条上限反复读盘。
            self._remember(self._series_cache, key, frame, limit=self._series_cache_size)
        return frame

    def _invalidate_product(self, product: str) -> None:
        """换月表更新后丢弃该品种的派生缓存（日终追加换月记录时调用）。"""
        name = str(product)
        self._rolls_cache.pop(name, None)
        for cache in (self._spliced_cache, self._gap_events_cache):
            for key in [item for item in cache if item[0] == name]:
                cache.pop(key, None)

    def raw_series(self, contract: str, period: str = "1h", end: int | None = None) -> pd.DataFrame:
        """具体合约原始 K 线（全量缓存 + `end` 切片）。

        供回测 `Market.real` / `contract_series` / `close_oi` 复用同一份缓存：同一次 Walk-Forward
        内重复读取同一合约不再触发 CSV 解析（D-59）。
        """
        return self._slice_end(self._series(contract, period), end)

    # -- 换月表 ---------------------------------------------------------------
    def exchange_for(self, product: str) -> str:
        if self._exchange:
            return self._exchange
        rolls = self.store.load_rolls(product)
        if rolls.empty:
            raise ValueError(f"{product} 缺少换月表，无法推断交易所")
        return exchange_of(str(rolls["contract"].iloc[-1]))

    def main_symbol(self, product: str) -> str:
        return main_symbol(product, self.exchange_for(product))

    def rolls(self, product: str, end: int | None = None) -> pd.DataFrame:
        """换月表，只保留 `trading_day ≤ end` 的记录（设计 §3.5 第 8 条）。"""
        key = str(product)
        frame = self._rolls_cache.get(key)
        if frame is None:
            frame = self.store.load_rolls(product)
            self._remember(self._rolls_cache, key, frame)
        return frame if end is None or frame.empty else self._slice_end(frame, end)

    def main_contract(self, product: str, trading_day: int) -> str:
        """某交易日的主力合约：换月表中 `trading_day ≤ day` 的最后一条（无记录时返回空串）。

        直接读盘（不经缓存）：本方法用于日终/同步的一次性判定，读到最新换月表更重要。
        """
        frame = self.store.load_rolls(product)
        if frame.empty:
            return ""
        usable = frame[frame["trading_day"] <= int(trading_day)]
        source = usable if not usable.empty else frame.iloc[[0]]
        return str(source["contract"].iloc[-1])

    def on_daily_close(self, product: str, underlying: str, trading_day: int) -> RollEvent | None:
        """日终把当日主力合约写入换月表；主力变化时返回 `RollEvent`（设计 §3.5 第 1、3 条）。

        写盘路径直接读最新换月表，写完丢弃本品种的派生缓存，避免覆盖其他进程的更新。
        """
        frame = self.store.load_rolls(product)
        if frame.empty:
            new_row = pd.DataFrame({"trading_day": [int(trading_day)], "contract": [str(underlying)]})
            self.store.save_rolls(product, new_row)
            self._invalidate_product(product)
            return None
        previous = str(frame["contract"].iloc[-1])
        if previous == str(underlying):
            return None
        gap = self.gap_between(previous, str(underlying), int(trading_day))
        new_row = pd.DataFrame({"trading_day": [int(trading_day)], "contract": [str(underlying)]})
        self.store.save_rolls(product, pd.concat([frame, new_row], ignore_index=True))
        self._invalidate_product(product)
        return RollEvent(product=product, trading_day=int(trading_day), old=previous, new=str(underlying), gap=gap)

    # -- 价差与前复权 ---------------------------------------------------------
    def last_close_before(
        self, contract: str, trading_day: int, period: str = "1h", end: int | None = None
    ) -> float | None:
        """该合约在 `trading_day` 之前最后一根有成交 1H 的收盘价（设计 §3.5 第 3 条）。"""
        series = self._traded(contract, period, end)
        if series.empty:
            return None
        usable = series[series["trading_day"] < int(trading_day)]
        if usable.empty:
            return None
        return float(usable["close"].iloc[-1])

    def gap_between_detail(
        self,
        old: str,
        new: str,
        trading_day: int,
        period: str = "1h",
        lookback: int = GAP_SEARCH_DAYS,
        end: int | None = None,
    ) -> tuple[float, bool]:
        """换月日 d 的价差 `gap = close_Y − close_X`（设计 §3.5 第 3 条）。

        优先取 d 之前 `lookback` 个交易日内 X 与 Y 都有成交的最近**同一根** 1H（起点相同）的收盘价；
        找不到时退回各自最后一根有成交 1H 的收盘价，第二个返回值为 True（计入数据报告
        `roll_gap_fallback`）。缺数据时返回 `(0.0, True)`。`end` 为本折的数据读取上限（§7.1）。
        """
        day = int(trading_day)
        old_traded = self._traded(old, period, end)
        new_traded = self._traded(new, period, end)
        if old_traded.empty or new_traded.empty:
            return 0.0, True
        days = sorted(
            {int(value) for value in old_traded["trading_day"]}
            | {int(value) for value in new_traded["trading_day"]}
        )
        window = set([value for value in days if value < day][-max(int(lookback), 1):])
        left = old_traded[old_traded["trading_day"].isin(window)].loc[:, ["datetime", "close"]]
        right = new_traded[new_traded["trading_day"].isin(window)].loc[:, ["datetime", "close"]]
        if not left.empty and not right.empty:
            common = left.merge(right, on="datetime", suffixes=("_old", "_new"))
            if not common.empty:
                row = common.sort_values("datetime").iloc[-1]
                return float(row["close_new"]) - float(row["close_old"]), False
        old_close = self.last_close_before(old, day, period, end)
        new_close = self.last_close_before(new, day, period, end)
        if old_close is None or new_close is None:
            return 0.0, True
        return float(new_close - old_close), True

    def gap_between(
        self, old: str, new: str, trading_day: int, period: str = "1h", end: int | None = None
    ) -> float:
        """换月日价差（设计 §3.5 第 3 条）；是否回退见 `gap_between_detail`。"""
        return self.gap_between_detail(old, new, trading_day, period, end=end)[0]

    def _traded(self, contract: str, period: str, end: int | None = None) -> pd.DataFrame:
        """该合约的有成交行（`volume > 0`）：无成交行的收盘价是占位/陈旧价（规则页 K4）。"""
        key = (str(contract), str(period))
        cached = self._traded_cache.get(key)
        if cached is None:
            series = self._series(contract, period)
            cached = series if series.empty else series[series["volume"] > 0]
            self._remember(self._traded_cache, key, cached)
        return cached if end is None or cached.empty else self._slice_end(cached, end)

    def roll_gap_events(self, product: str, end: int | None = None, period: str = "1h") -> list[dict[str, Any]]:
        """每次换月的价差与是否回退（设计 §3.5 第 3 条、§3.9 数据报告口径）。

        D-59：结果按 (品种, 周期, end) 缓存；价差只用换月日之前的数据，因此同一 end 下多次调用
        （一次 wf 的三个尺度）完全命中缓存，且**不构造 `trading_day > end` 的事件**（§3.5 第 8 条）。
        """
        key = (str(product), str(period), None if end is None else int(end))
        events = self._gap_events_cache.get(key)
        if events is None:
            frame = self.rolls(product, end)
            events = []
            previous: str | None = None
            for _, row in frame.iterrows():
                day, contract = int(row["trading_day"]), str(row["contract"])
                if previous is not None and contract != previous:
                    gap, fallback = self.gap_between_detail(previous, contract, day, period, end=end)
                    events.append(
                        {"trading_day": day, "old": previous, "new": contract, "gap": gap, "fallback": fallback}
                    )
                previous = contract
            self._remember(self._gap_events_cache, key, events, self._frame_cache_size)
        return [dict(event) for event in events]

    def roll_gap_stats(self, product: str, end: int | None = None, period: str = "1h") -> dict[str, Any]:
        """`roll_gap_fallback` 统计（设计 §3.10 第 7 条数据报告必含项）。"""
        events = self.roll_gap_events(product, end, period)
        fallback_days = [event["trading_day"] for event in events if event["fallback"]]
        return {
            "rolls": len(events),
            "roll_gap_fallback": len(fallback_days),
            "fallback_days": fallback_days,
        }


    def adjusted(self, product: str, period: str = "1h", end: int | None = None) -> pd.DataFrame:
        """加法前复权信号序列（设计 §3.5 第 2~4、8、10 条）。

        价格来自**具体合约 1H 序列**按换月表逐交易日拼接（`spliced`），`trading_day ≤ E` 的换月记录的 gap
        累加到该换月日之前的全部行；E 之前最新一段保持真实价格（`adj = 0`）。因此
        `复权价 − adj == 该行所属具体合约的真实价` 逐行成立（§3.5 第 7 条门禁按 0 误差通过）。
        """
        frame = self.spliced(product, period, end)
        if frame.empty:
            return empty_frame(ADJUSTED_COLUMNS)
        gaps = [(event["trading_day"], event["gap"]) for event in self.roll_gap_events(product, end, period)]
        out = frame.reset_index(drop=True).copy()
        adj = np.zeros(len(out), dtype=float)
        days = out["trading_day"].to_numpy(dtype="int64")
        for roll_day, gap in gaps:
            adj += np.where(days < roll_day, gap, 0.0)
        out["adj"] = adj
        for column in ("open", "high", "low", "close"):
            out[column] = out[column].astype(float) + adj
        return out.loc[:, [c for c in ADJUSTED_COLUMNS if c in out.columns]]

    # -- 具体合约拼接的真实价格序列 -------------------------------------------
    def _splice_parts(
        self,
        product: str,
        period: str,
        end: int | None,
        cache: dict[str, pd.DataFrame] | None = None,
    ) -> tuple[pd.DataFrame, list[tuple[str, pd.DataFrame]]]:
        """按换月表逐交易日切分具体合约序列，返回 (换月表, [(合约, 该段原始行)])（设计 §3.5 第 1、4 条）。"""
        rolls = self.rolls(product, end)
        parts: list[tuple[str, pd.DataFrame]] = []
        if rolls.empty:
            return rolls, parts
        loaded: dict[str, pd.DataFrame] = {} if cache is None else cache

        def series_of(contract: str) -> pd.DataFrame:
            if contract in loaded:
                return loaded[contract]
            series = self._slice_end(self._series(contract, period), end)
            loaded[contract] = series
            return series

        days = [int(day) for day in rolls["trading_day"].to_numpy(dtype="int64")]
        contracts = [str(name) for name in rolls["contract"].to_numpy()]
        for index, contract in enumerate(contracts):
            series = series_of(contract)
            if series.empty:
                continue
            start = None if index == 0 else days[index]
            stop = days[index + 1] if index + 1 < len(days) else None
            mask = pd.Series(True, index=series.index)
            if start is not None:
                # 换月切段起点（§3.5 第 4 条），不是 trade_start 截断（规则页 Q2）。
                mask &= series["trading_day"] >= start  # rules:allow-trade-window
            if stop is not None:
                mask &= series["trading_day"] < stop
            parts.append((contract, series[mask]))
        return rolls, parts

    def spliced(self, product: str, period: str = "1h", end: int | None = None) -> pd.DataFrame:
        """具体合约拼接的真实价格主连序列（设计 §3.5 第 1、4、10 条）。

        每根 K 线取换月表归属合约自身的 1H 行；`volume == 0` 的无成交行剔除（其收盘价是占位/陈旧价，
        不可作为信号输入，K4）。同一 datetime 只保留最后一根。

        D-59：结果按 (品种, 周期, end) 缓存，一次 wf 的三个尺度共用同一 end；每次仍由 `kline/`
        原始数据重算，且只使用 `trading_day ≤ end` 的换月记录与行（§3.5 第 8 条、规则页 Q2）。
        """
        key = (str(product), str(period), None if end is None else int(end))
        cached = self._spliced_cache.get(key)
        if cached is not None:
            return cached.copy()
        frame = self._build_spliced(product, period, end)
        self._remember(self._spliced_cache, key, frame, self._frame_cache_size)
        return frame.copy()

    def _build_spliced(self, product: str, period: str, end: int | None) -> pd.DataFrame:
        """按 `end` 拼接；只用换月切段边界，不受 trade_start 影响（规则页 Q2）。"""
        _rolls, parts = self._splice_parts(product, period, end)
        frames: list[pd.DataFrame] = []
        for contract, part in parts:
            if part.empty:
                continue
            traded = part[part["volume"] > 0]
            if traded.empty:
                continue
            piece = traded.copy()
            piece["contract"] = contract
            frames.append(piece)
        if not frames:
            return empty_frame(SPLICED_COLUMNS)
        out = pd.concat(frames, ignore_index=True)
        out = out.drop_duplicates("datetime", keep="last").sort_values("datetime").reset_index(drop=True)
        return out.loc[:, [c for c in SPLICED_COLUMNS if c in out.columns]]

    def splice_diagnostics(self, product: str, period: str = "1h", end: int | None = None) -> dict[str, Any]:
        """拼接统计（设计 §3.9 数据报告口径）：剔除的无成交行数与每个交易日的有成交槽位数。"""
        _rolls, parts = self._splice_parts(product, period, end)
        checked = 0
        dropped_zero = 0
        per_day: dict[int, int] = {}
        for _contract, part in parts:
            if part.empty:
                continue
            checked += int(len(part))
            traded = part[part["volume"] > 0]
            dropped_zero += int(len(part) - len(traded))
            for day, count in traded["trading_day"].astype("int64").value_counts().items():
                per_day[int(day)] = per_day.get(int(day), 0) + int(count)
        counts = list(per_day.values())
        ordered_days = sorted(per_day)
        ordered_counts = [per_day[day] for day in ordered_days]
        expected = max(set(counts), key=counts.count) if counts else 0  # 众数：该品种每个交易日的有成交槽位数
        gap_days = 0
        gap_missing = 0
        for index, count in enumerate(ordered_counts):
            if count >= expected:
                continue
            neighbours = []
            if index > 0:
                neighbours.append(ordered_counts[index - 1])
            if index + 1 < len(ordered_counts):
                neighbours.append(ordered_counts[index + 1])
            # 只把"前后交易日都有完整槽位、本日缺"的日算作数据缺口；历史上未开夜盘的整段不算缺口
            if neighbours and max(neighbours) >= expected:
                gap_days += 1
                gap_missing += expected - count
        return {
            "rows_checked": checked,
            "rows_traded": sum(counts),
            "dropped_zero_volume": dropped_zero,
            "expected_slots_per_day": expected,
            "missing_slots": sum(max(0, expected - count) for count in counts),
            "gap_days": gap_days,
            "gap_missing_slots": gap_missing,
            "day_counts": per_day,
        }

    def roll_alignment(self, product: str, period: str = "1h", end: int | None = None) -> list[dict[str, Any]]:
        """换月表的换月日与 `KQ.m` 实际拼接日核对（设计 §3.5 第 1、11 条，只用于数据报告）。

        对每个换月日 d，取该日第一根有成交的 K 线，比较 `KQ.m` 的收盘价与新/旧合约各自在该时刻的收盘价：
        `kq_match = "new"` 表示 `KQ.m` 在 d 已切换到新合约；`"old"` 表示 `KQ.m` 仍用旧合约（换月表比
        `KQ.m` 晚一天）；其余为 `"other"` / `"missing"`。价差容忍 `ROLL_ALIGN_TOLERANCE_TICKS` 跳。
        """
        rolls = self.rolls(product, end)
        if rolls.empty:
            return []
        meta = self.store.load_contracts()
        main = self.store.load(self.main_symbol(product), period, end=end)
        main_close = (
            {}
            if main.empty
            else {int(k): float(v) for k, v in zip(main["datetime"].astype("int64"), main["close"].astype(float))}
        )
        cache: dict[str, pd.DataFrame] = {}
        _rolls, parts = self._splice_parts(product, period, end, cache)
        first_bar: dict[tuple[str, int], int] = {}
        for contract, part in parts:
            if part.empty:
                continue
            traded = part[part["volume"] > 0]
            if traded.empty:
                continue
            grouped = traded.groupby(traded["trading_day"].astype("int64"))
            for day, frame in grouped:
                first_bar.setdefault((contract, int(day)), int(frame["datetime"].astype("int64").min()))

        def close_at(contract: str | None, stamp: int | None) -> float | None:
            if not contract or stamp is None:
                return None
            series = cache.get(contract)
            if series is None:
                series = self.store.load(contract, period, end=end)
                cache[contract] = series
            if series is None or series.empty:
                return None
            hit = series[series["datetime"].astype("int64") == int(stamp)]
            return None if hit.empty else float(hit["close"].iloc[0])

        out: list[dict[str, Any]] = []
        previous: str | None = None
        for row in rolls.itertuples(index=False):
            day, contract = int(row.trading_day), str(row.contract)
            if previous is not None and contract != previous:
                stamp = first_bar.get((contract, day))
                tick = float(meta.get(contract, {}).get("price_tick", 0) or 0) or 1.0
                kq = None if stamp is None else main_close.get(int(stamp))
                new_close = close_at(contract, stamp)
                old_close = close_at(previous, stamp)
                match = "missing"
                if kq is not None:
                    scale = ROLL_ALIGN_TOLERANCE_TICKS * tick
                    if new_close is not None and abs(kq - new_close) <= scale:
                        match = "new"
                    elif old_close is not None and abs(kq - old_close) <= scale:
                        match = "old"
                    else:
                        match = "other"
                out.append(
                    {
                        "trading_day": day,
                        "old": previous,
                        "new": contract,
                        "kq_close": kq,
                        "old_close": old_close,
                        "new_close": new_close,
                        "kq_match": match,
                    }
                )
            previous = contract
        return out

    def contract_series(
        self, product: str, trading_days: Iterable[int], rolls: pd.DataFrame | None = None
    ) -> list[str]:
        """每根 K 线所属具体合约：换月表中 `trading_day ≤ 当日` 的最后一条（夜盘起即属新合约，§3.5 第 1 条）。"""
        frame = self.store.load_rolls(product) if rolls is None else rolls
        if frame.empty:
            return ["" for _ in trading_days]
        days = frame["trading_day"].to_numpy(dtype="int64")
        contracts = frame["contract"].astype(str).to_numpy()
        out: list[str] = []
        for day in trading_days:
            index = int(np.searchsorted(days, int(day), side="right")) - 1
            out.append(str(contracts[index]) if index >= 0 else str(contracts[0]))
        return out

    # -- 校验与真实收益率 -----------------------------------------------------
    def adjusted_consistency(self, product: str, period: str = "1h", end: int | None = None) -> float:
        """逐行校验 `复权价 − adj == 具体合约真实价`，返回最大误差（跳），见设计 §3.5 第 7 条。"""
        from cta.data.bars import check_adjusted_consistency

        adjusted = self.adjusted(product, period, end)
        if adjusted.empty:
            return 0.0
        meta = self.store.load_contracts()
        worst = 0.0
        for contract in sorted({str(name) for name in adjusted["contract"].unique() if str(name)}):
            real = self.store.load(contract, period, end=end)
            if real.empty:
                continue
            real = real[real["volume"] > 0]  # 无成交行不参与价格校验（设计 §3.7 零成交口径）
            if real.empty:
                continue
            tick = float(meta.get(contract, {}).get("price_tick", 0) or 0)
            if tick <= 0:
                worst = float("inf")
                continue
            worst = max(worst, check_adjusted_consistency(adjusted[adjusted["contract"] == contract], real, price_tick=tick))
        return worst

    def real_daily_returns(self, product: str, period: str = "1d", end: int | None = None) -> pd.Series:
        """真实价格日收益率（设计 §3.5 第 6 条）：同一合约内 `close/prev_close − 1`，换月日取新合约自身前收。"""
        rolls = self.rolls(product, end)
        main = self.store.load(self.main_symbol(product), period, end=end)
        if main.empty:
            return pd.Series(dtype="float64")
        main = main.reset_index(drop=True)
        contracts = self.contract_series(product, main["trading_day"], rolls)
        out: dict[int, float] = {}
        cache: dict[str, pd.DataFrame] = {}
        for day, contract in zip(main["trading_day"].astype("int64"), contracts):
            if not contract:
                continue
            if contract not in cache:
                cache[contract] = self.store.load(contract, period, end=end)
            series = cache[contract]
            if series.empty:
                continue
            usable = series[series["trading_day"] <= int(day)]
            if len(usable) < 2:
                continue
            last = float(usable["close"].iloc[-1])
            prev = float(usable["close"].iloc[-2])
            if prev > 0:
                out[int(day)] = last / prev - 1.0
        result = pd.Series(out, dtype="float64")
        result.index.name = "trading_day"
        return result.sort_index()




def roll_plan(
    product: str,
    trading_day: int,
    held_contract: str,
    main_contract: str,
    daily_oi: Callable[[str, int], int | None],
    forced_day: int,
    cfg: RollConfig,
    *,
    prev_day: Callable[[int], int] | None = None,
    next_day: Callable[[int], int] | None = None,
    candidates: Sequence[str] = (),
    expiry: Callable[[str], int | None] | None = None,
) -> RollPlan | None:
    """持仓换月判定（设计 §6.2、§3.9；回测与实盘共用同一纯函数）。

    - 常规：`main_contract ≠ held_contract` 且 `close_oi_new ≥ oi_ratio × close_oi_old` 在 d 与之前的
      `confirm_days − 1` 个交易日均成立 → 生成计划，`forced = False`。
    - 强制：`trading_day ≥ forced_day` → 必须换月或离场；主力和持仓相同时取"到期晚于持仓合约中前一交易日
      `close_oi` 最大者"（需传入 `candidates` 与 `expiry`，见设计 §6.2 强制期限）。

    `daily_oi(contract, day)` 返回该合约该交易日日线 `close_oi`；`prev_day` / `next_day` 默认按 ±1 自然日，
    实盘与回测传入交易日历以跨周末与节假日。计划的执行日为 d 之后第一个交易日（§6.2 执行行）。
    """
    back = prev_day or (lambda day: day - 1)
    forward = next_day or (lambda day: day + 1)

    def qualifies(new_contract: str) -> bool:
        for step in range(max(int(cfg.confirm_days), 1)):
            day = _walk_back(back, trading_day, step)
            oi_new = daily_oi(new_contract, day)
            oi_old = daily_oi(held_contract, day)
            if oi_new is None or oi_old is None:
                return False
            if float(oi_new) < float(cfg.oi_ratio) * float(oi_old):
                return False
        return True

    forced = int(trading_day) >= int(forced_day)
    if forced:
        target = main_contract if main_contract and main_contract != held_contract else None
        if target is None:
            target = _far_contract(held_contract, candidates, expiry, daily_oi, back(trading_day))
        if not target or target == held_contract:
            return None
        return RollPlan(
            product=product,
            decided_day=int(trading_day),
            execute_day=int(forward(trading_day)),
            old=held_contract,
            new=str(target),
            forced=True,
        )

    if not main_contract or main_contract == held_contract:
        return None
    if not qualifies(main_contract):
        return None
    return RollPlan(
        product=product,
        decided_day=int(trading_day),
        execute_day=int(forward(trading_day)),
        old=held_contract,
        new=str(main_contract),
        forced=False,
    )


def _walk_back(prev_day: Callable[[int], int], trading_day: int, steps: int) -> int:
    day = int(trading_day)
    for _ in range(steps):
        day = int(prev_day(day))
    return day


def _far_contract(
    held_contract: str,
    candidates: Sequence[str],
    expiry: Callable[[str], int | None] | None,
    daily_oi: Callable[[str, int], int | None],
    day: int,
) -> str | None:
    """强制换月且主力未变时：到期晚于持仓合约的候选里取前一交易日 `close_oi` 最大者（设计 §6.2）。"""
    if not candidates:
        return None
    held_expiry = None if expiry is None else expiry(held_contract)
    best: tuple[float, str] | None = None
    for contract in candidates:
        if contract == held_contract:
            continue
        if expiry is not None:
            contract_expiry = expiry(contract)
            if contract_expiry is None:
                continue
            if held_expiry is not None and contract_expiry <= held_expiry:
                continue
        oi = daily_oi(contract, int(day))
        if oi is None:
            continue
        if best is None or float(oi) > best[0]:
            best = (float(oi), str(contract))
    return None if best is None else best[1]


def shift_price_across_roll(price: float, gap: float) -> float:
    """换月边界把旧合约价格换算到新合约：`ref_new = ref_old + gap`（设计 §6.1、§7.1）。

    回测（`backtest.engine`）与实盘（`cta.execution`）共用本函数，避免两端口径漂移。
    """
    return float(price) + float(gap)

