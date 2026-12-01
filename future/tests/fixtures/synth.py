"""测试用的合成数据构造器（不联网，设计 §3.6 口径的交易日历与交易时段）。"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Iterable, Sequence

import pandas as pd

from cta.clock import SessionSpan, TradingCalendar, TradingHours, to_ns


def ns(moment: str) -> int:
    """`"2026-12-01 09:00"` → 北京时间纳秒时间戳。"""
    return to_ns(datetime.fromisoformat(moment))


def weekday_calendar(start: str, end: str, skip: Iterable[str] = ()) -> TradingCalendar:
    """构造一段工作日交易日历（周末与 `skip` 中的日期为非交易日）。"""
    skipped = {date.fromisoformat(item) for item in skip}
    current = date.fromisoformat(start)
    last = date.fromisoformat(end)
    rows: list[tuple[date, bool]] = []
    while current <= last:
        trading = current.weekday() < 5 and current not in skipped
        rows.append((current, trading))
        current += timedelta(days=1)
    return TradingCalendar.from_rows(rows)


def hours_with_night(
    day: Sequence[Sequence[str]] = (("09:00", "10:15"), ("10:30", "11:30"), ("13:30", "15:00")),
    night: Sequence[Sequence[str]] = (("21:00", "23:00"),),
) -> TradingHours:
    """构造带夜盘的交易时段（设计 §3.6 常见结构）。"""
    return TradingHours(
        day=tuple(SessionSpan.parse(list(span), night=False) for span in day),
        night=tuple(SessionSpan.parse(list(span), night=True) for span in night),
    )


def bar_rows(
    specs: Sequence[tuple[date | str, str, float, float, float, float, int]],
    contract: str = "DCE.c2501",
    trading_day: int | None = None,
) -> pd.DataFrame:
    """由 (日期, 起点时分, open, high, low, close, volume) 生成 K 线 DataFrame。"""
    rows = []
    for day, clock, open_, high, low, close, volume in specs:
        text = f"{day} {clock}" if isinstance(day, str) else f"{day.isoformat()} {clock}"
        rows.append(
            {
                "datetime": ns(text),
                "trading_day": int(trading_day or 0),
                "open": float(open_),
                "high": float(high),
                "low": float(low),
                "close": float(close),
                "volume": int(volume),
                "open_oi": 1000,
                "close_oi": 1100,
                "contract": contract,
            }
        )
    return pd.DataFrame(rows)


def ohlc_frame(values: Sequence[tuple[float, float, float, float]], start: str = "2026-01-05") -> pd.DataFrame:
    """由 (open, high, low, close) 生成连续日线（每交易日一根）。"""
    rows = []
    day = date.fromisoformat(start)
    for open_, high, low, close in values:
        rows.append(
            {
                "datetime": to_ns(datetime.combine(day, time(0, 0))),
                "trading_day": day.year * 10000 + day.month * 100 + day.day,
                "open": float(open_),
                "high": float(high),
                "low": float(low),
                "close": float(close),
                "volume": 100,
                "open_oi": 1000,
                "close_oi": 1000,
                "contract": "DCE.c2501",
            }
        )
        day += timedelta(days=1)
    return pd.DataFrame(rows)
