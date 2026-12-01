"""交易时段、交易日归属与 K 线收盘判定（BarClock）。

设计 §3.6 交易日归属与 H4 时段线、§3.8 K 线收盘判定、§6.6 调度。
时段一律来自 `quote.trading_time`（day / night 两段列表），不使用需付费权限的交易状态接口（规则页 K1）。
时间全部为北京时间 naive datetime，K 线 datetime 为北京时间纳秒。
"""

from __future__ import annotations

import csv
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping, Sequence

from cta.models import Bar

#: 设计 §3.6：夜盘基准分割点（18:00 之后、03:00 之前）。
NIGHT_BASE_AFTER = time(18, 0)
NIGHT_BASE_BEFORE = time(3, 0)

#: 设计 §3.6：H4 时段线的时间窗（数据驱动分组，供回测使用）。
H4_WINDOWS: tuple[tuple[time, time], ...] = (
    (time(21, 0), time(3, 0)),      # 夜盘段（跨午夜）
    (time(9, 0), time(11, 30)),     # 上午段
    (time(13, 30), time(15, 0)),    # 下午段
)

#: 北京时间 = UTC+8；TqSdk 的纳秒时间戳为 Unix epoch（UTC），故与北京时间 naive datetime
#: 互转时以 1970-01-01 08:00 为北京时间的零点（规则页 K5；实测 2026-12-01 14:00 柱 = 1796104800000000000）。
_EPOCH = datetime(1970, 1, 1, 8, 0)


def to_ns(moment: datetime) -> int:
    """北京时间 → 纳秒时间戳（与 TqSdk K 线 datetime 同口径，规则页 K5）。"""
    return int((moment - _EPOCH).total_seconds() * 1_000_000_000)


def from_ns(value: int) -> datetime:
    """纳秒时间戳 → 北京时间 naive datetime（规则页 K5：显式按北京时间解释）。"""
    return _EPOCH + timedelta(microseconds=int(value) // 1_000)


def date_of(day: int) -> date:
    """YYYYMMDD → date。"""
    value = int(day)
    return date(value // 10000, (value // 100) % 100, value % 100)


def _day_int(value: object) -> int:
    if isinstance(value, datetime):
        return value.year * 10000 + value.month * 100 + value.day
    if isinstance(value, date):
        return value.year * 10000 + value.month * 100 + value.day
    if isinstance(value, str):
        return int(value.strip().replace("-", "").replace("/", "")[:8])
    return int(value)  # type: ignore[arg-type]


class TradingCalendar:
    """交易日历：交易日集合与前后交易日查询（设计 §3.6、§3.1）。"""

    def __init__(self, days: Iterable[int]) -> None:
        values = sorted({int(day) for day in days})
        if not values:
            raise ValueError("交易日历不能为空")
        self._days: tuple[int, ...] = tuple(values)
        self._set = set(self._days)

    # -- 构造 -----------------------------------------------------------------
    @classmethod
    def from_rows(cls, rows: Iterable[Sequence[object]]) -> "TradingCalendar":
        """由 (日期, 是否交易日) 行构造；日期支持 date / datetime / 'YYYY-MM-DD' / YYYYMMDD。"""
        days: list[int] = []
        for row in rows:
            day_value, trading = row[0], row[1]
            if str(trading).strip().lower() in {"false", "0", "no"}:
                continue
            days.append(_day_int(day_value))
        return cls(days)

    @classmethod
    def load(cls, path: str | Path) -> "TradingCalendar":
        """读取 data/calendar.csv（列：date, trading）。"""
        with Path(path).open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            rows = [(item["date"], item.get("trading", "True")) for item in reader]
        return cls.from_rows(rows)

    # -- 查询 -----------------------------------------------------------------
    @property
    def days(self) -> tuple[int, ...]:
        return self._days

    def is_trading_day(self, day: int) -> bool:
        return int(day) in self._set

    def is_trading_date(self, value: date) -> bool:
        return _day_int(value) in self._set

    def next_trading_day(self, day: int) -> int:
        """严格晚于 `day` 的第一个交易日。"""
        index = bisect_right(self._days, int(day))
        if index >= len(self._days):
            raise ValueError(f"交易日历未覆盖 {day} 之后的日期")
        return self._days[index]

    def prev_trading_day(self, day: int) -> int:
        """严格早于 `day` 的最后一个交易日。"""
        index = bisect_left(self._days, int(day)) - 1
        if index < 0:
            raise ValueError(f"交易日历未覆盖 {day} 之前的日期")
        return self._days[index]

    def day_or_next(self, day: int) -> int:
        """`day` 是交易日则返回自身，否则返回之后的第一个交易日。"""
        return int(day) if self.is_trading_day(day) else self.next_trading_day(day)

    def trading_days_between(self, start: int, end: int) -> tuple[int, ...]:
        """闭区间 [start, end] 内的交易日。"""
        return self._days[bisect_left(self._days, int(start)) : bisect_right(self._days, int(end))]

    def holiday_closed_days(self, day: int) -> int:
        """本交易日与下一交易日之间的自然日差 − 1（设计 §4.5 第 14 条）。"""
        next_day = self.next_trading_day(day)
        return (date_of(next_day) - date_of(day)).days - 1

    def trading_day_of(self, moment: datetime) -> int:
        """K 线起点 → 交易日（设计 §3.6）。

        `t ≥ 18:00`：基准日为 t 的日历日，交易日为严格晚于基准日的第一个交易日；
        `t < 03:00`：基准日为前一个日历日，交易日为严格晚于基准日的第一个交易日；
        其余（日盘）：交易日为当日（当日非交易日时取之后的第一个交易日）。
        """
        clock = moment.time()
        if clock >= NIGHT_BASE_AFTER:
            return self.next_trading_day(_day_int(moment.date()))
        if clock < NIGHT_BASE_BEFORE:
            base = moment.date() - timedelta(days=1)
            return self.next_trading_day(_day_int(base))
        return self.day_or_next(_day_int(moment.date()))


@dataclass(frozen=True)
class SessionSpan:
    """一个交易时段的起止（`"HH:MM"` 或 `"HH:MM:SS"`）。"""

    start: time
    end: time
    night: bool

    @staticmethod
    def parse(raw: Sequence[str], night: bool) -> "SessionSpan":
        return SessionSpan(start=_parse_time(raw[0]), end=_parse_time(raw[1]), night=night)


def _parse_time(text: str) -> time:
    parts = [int(part) for part in str(text).split(":")]
    while len(parts) < 3:
        parts.append(0)
    return time(parts[0], parts[1], parts[2])


@dataclass(frozen=True)
class TradingHours:
    """某品种的交易时段（来自 `quote.trading_time`，设计 §3.1、§3.6）。"""

    day: tuple[SessionSpan, ...]
    night: tuple[SessionSpan, ...]

    @classmethod
    def from_trading_time(cls, trading_time: Mapping[str, Sequence[Sequence[str]]]) -> "TradingHours":
        if not isinstance(trading_time, Mapping):
            raise TypeError("trading_time 需要包含 day / night 的映射")
        day = tuple(SessionSpan.parse(item, night=False) for item in trading_time.get("day", ()))
        night = tuple(SessionSpan.parse(item, night=True) for item in trading_time.get("night", ()))
        if not day and not night:
            raise ValueError("trading_time 不含任何交易时段")
        return cls(day=day, night=night)

    def sessions_for(
        self, calendar: TradingCalendar, trading_day: int
    ) -> tuple[tuple[datetime, datetime], ...]:
        """某交易日的全部时段绝对起止：夜盘在前一交易日的日历日，日盘在当日（设计 §3.6）。"""
        spans: list[tuple[datetime, datetime]] = []
        try:
            night_date = date_of(calendar.prev_trading_day(trading_day))
        except ValueError:
            night_date = None
        if night_date is not None:
            for span in self.night:
                start = datetime.combine(night_date, span.start)
                spans.append((start, _end_of(start, span.end)))
        day_date = date_of(trading_day)
        for span in self.day:
            start = datetime.combine(day_date, span.start)
            spans.append((start, _end_of(start, span.end)))
        spans.sort()
        return tuple(spans)


def _end_of(start: datetime, end_time: time) -> datetime:
    end = datetime.combine(start.date(), end_time)
    if end <= start:  # 跨午夜（如 21:00–02:30）
        end += timedelta(days=1)
    return end


def h4_group(moment: datetime) -> int | None:
    """数据驱动 H4 分组（设计 §3.6）：按 K 线起点落入的时间窗返回 0/1/2，未落入返回 None。

    不依赖当前 `trading_time`，供回测与历史数据分组使用；夜盘段跨午夜。
    """
    clock = moment.time()
    if clock >= H4_WINDOWS[0][0] or clock < H4_WINDOWS[0][1]:
        return 0
    if H4_WINDOWS[1][0] <= clock < H4_WINDOWS[1][1]:
        return 1
    if H4_WINDOWS[2][0] <= clock < H4_WINDOWS[2][1]:
        return 2
    return None


def _shift_day(trading_day: int, delta: int) -> int:
    value = date_of(trading_day) + timedelta(days=delta)
    return value.year * 10000 + value.month * 100 + value.day


class BarClock:
    """K 线收盘判定（设计 §3.8）：理论结束时间 T_end、定时结算时刻 T_end + settle_delay_s。

    判定只依据 `quote.trading_time` 与交易日历，不调用需付费权限的交易状态接口（规则页 K1）。
    """

    def __init__(
        self,
        calendar: TradingCalendar,
        hours: Mapping[str, TradingHours],
        settle_delay_s: int = 3,
        duration_s: int = 3600,
    ) -> None:
        if duration_s <= 0:
            raise ValueError("duration_s 必须为正")
        self.calendar = calendar
        self._hours = dict(hours)
        self.settle_delay_s = int(settle_delay_s)
        self.duration_s = int(duration_s)

    # -- 时段查询 -------------------------------------------------------------
    def hours_for(self, product: str) -> TradingHours:
        try:
            return self._hours[product]
        except KeyError as exc:
            raise KeyError(f"缺少品种 {product} 的交易时段") from exc

    def sessions(self, product: str, trading_day: int) -> tuple[tuple[datetime, datetime], ...]:
        return self.hours_for(product).sessions_for(self.calendar, trading_day)

    def trading_day_of(self, start: datetime) -> int:
        return self.calendar.trading_day_of(start)

    def bar_end(self, product: str, start: datetime) -> datetime | None:
        """K 线理论结束时间 T_end：`[start, start+1h)` 内最后一段交易的结束时刻（设计 §3.8）。

        含休市的 K 线取最后一段交易的结束时刻；该槽位无交易时返回 None。
        """
        sessions = self.sessions(product, self.trading_day_of(start))
        window_end = start + timedelta(seconds=self.duration_s)
        ends = [min(end, window_end) for begin, end in sessions if begin < window_end and end > start]
        return max(ends) if ends else None

    def settle_time(self, product: str, start: datetime) -> datetime | None:
        """定时结算时刻 = T_end + settle_delay_s（设计 §3.8 第 1 条）。"""
        end = self.bar_end(product, start)
        return None if end is None else end + timedelta(seconds=self.settle_delay_s)

    def is_session_end(self, product: str, start: datetime) -> bool:
        """时段末尾判定：该 K 线结束在某个交易时段的末尾。"""
        end = self.bar_end(product, start)
        if end is None:
            return False
        day = self.trading_day_of(start)
        return any(end == session_end for _, session_end in self.sessions(product, day))

    def is_session_first_bar(self, product: str, start: datetime) -> bool:
        """时段首根判定（设计 §7.1 时段首根额外滑点、§4.5 开盘延迟口径）。"""
        day = self.trading_day_of(start)
        return any(start == begin for begin, _ in self.sessions(product, day))

    def is_trading(self, product: str, now: datetime) -> bool:
        """`now` 是否在 `quote.trading_time` 定义的交易时段内。"""
        trading_day = self.calendar.trading_day_of(now)
        return any(begin <= now < end for begin, end in self.sessions(product, trading_day))

    def session_end(self, product: str, now: datetime) -> datetime:
        """`now` 所在时段的结束时刻；不在时段内时返回下一个时段的结束时刻。"""
        trading_day = self.calendar.trading_day_of(now)
        sessions = self.sessions(product, trading_day)
        for begin, end in sessions:
            if begin <= now < end:
                return end
        for begin, end in sessions:
            if begin > now:
                return end
        next_day = self.calendar.next_trading_day(trading_day)
        sessions = self.sessions(product, next_day)
        if not sessions:
            raise ValueError(f"{product} 在 {next_day} 没有交易时段")
        return sessions[0][1]

    # -- 槽位与结算 -----------------------------------------------------------
    def slots(self, product: str, trading_day: int) -> tuple[tuple[datetime, datetime], ...]:
        """某交易日的全部 1H 槽位（起点, T_end），按时间升序。

        起点取时段起点与"上一窗口结束后交易恢复"的时刻；T_end 由 `bar_end` 按时间窗计算，
        因此含休市的槽位以其最后一段交易的结束时刻收尾（设计 §3.8）。
        """
        sessions = [span for span in self.sessions(product, trading_day) if span[0] < span[1]]
        if not sessions:
            return ()
        out: list[tuple[datetime, datetime]] = []
        cursor = sessions[0][0]
        limit = sessions[-1][1]
        guard = 0
        while cursor < limit and guard < 1000:
            guard += 1
            end = self.bar_end(product, cursor)
            if end is None or end <= cursor:
                cursor += timedelta(seconds=self.duration_s)
                continue
            out.append((cursor, end))
            if any(begin <= end < finish for begin, finish in sessions):
                cursor = end
            else:
                following = [begin for begin, _ in sessions if begin > end]
                if not following:
                    break
                cursor = min(following)
        return tuple(out)

    def closed_slots(
        self,
        product: str,
        now: datetime,
        lookback_days: int = 3,
    ) -> tuple[tuple[datetime, datetime], ...]:
        """截至 `now` 已到定时结算时刻（T_end + settle_delay_s ≤ now）的槽位（设计 §3.8）。"""
        trading_day = self.calendar.trading_day_of(now)
        days = self.calendar.trading_days_between(_shift_day(trading_day, -lookback_days), trading_day)
        out: list[tuple[datetime, datetime]] = []
        for day in days:
            for slot in self.slots(product, day):
                if slot[1] + timedelta(seconds=self.settle_delay_s) <= now:
                    out.append(slot)
        return tuple(out)

    def closed_bars(
        self,
        now: datetime,
        fetch: Callable[[str, datetime], Bar | None] | None = None,
        lookback_days: int = 3,
    ) -> list[Bar]:
        """设计 §3.8 的 `closed_bars(now)`：对每个已到期槽位取回 K 线。

        `fetch(product, slot_start)` 返回该槽位的已结算 `Bar`，取不到时返回 None，本批该品种不产生信号。
        同一根 K 线只确认一次由调用方按 `datetime` 去重（设计 §3.8）。
        """
        if fetch is None:
            return []
        bars: list[Bar] = []
        for product in self._hours:
            for start, _ in self.closed_slots(product, now, lookback_days):
                bar = fetch(product, start)
                if bar is not None:
                    bars.append(bar)
        return bars



