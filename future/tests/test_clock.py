"""交易时钟：交易日归属（含夜盘/跨午夜/节前）、时段判定、T_end 与 1H 槽位、H4 分组。设计 §3.6、§3.8。"""

from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd
import pytest

from cta.clock import BarClock, TradingCalendar, from_ns, h4_group, to_ns
from cta.data import bars as bars_module
from tests.fixtures.synth import hours_with_night, ns, weekday_calendar


@pytest.fixture()
def calendar() -> TradingCalendar:
    # 2026-11-30 是周一；跳过 2026-12-04（周五）模拟节假日
    return weekday_calendar("2026-11-02", "2026-12-31", skip=["2026-12-04"])


@pytest.fixture()
def clock(calendar: TradingCalendar) -> BarClock:
    return BarClock(calendar, {"c": hours_with_night()}, settle_delay_s=3)


def test_day_bar_trading_day_is_same_day(calendar: TradingCalendar) -> None:
    assert calendar.trading_day_of(datetime(2026, 11, 30, 9, 0)) == 20261130
    assert calendar.trading_day_of(datetime(2026, 11, 30, 14, 30)) == 20261130


def test_night_bar_belongs_to_next_trading_day(calendar: TradingCalendar) -> None:
    assert calendar.trading_day_of(datetime(2026, 11, 30, 21, 0)) == 20261201
    # 周四夜盘后 2026-12-04 被设为非交易日 → 归属下一个交易日（周一 2026-12-07）
    assert calendar.trading_day_of(datetime(2026, 12, 3, 21, 0)) == 20261207
    assert calendar.trading_day_of(datetime(2026, 12, 11, 21, 0)) == 20261214


def test_after_midnight_belongs_to_next_trading_day(calendar: TradingCalendar) -> None:
    assert calendar.trading_day_of(datetime(2026, 12, 12, 1, 0)) == 20261214
    assert calendar.trading_day_of(datetime(2026, 12, 1, 1, 0)) == 20261201


def test_holiday_closed_days(calendar: TradingCalendar) -> None:
    assert calendar.holiday_closed_days(20261203) == 3
    assert calendar.holiday_closed_days(20261130) == 0


def test_next_prev_trading_day(calendar: TradingCalendar) -> None:
    assert calendar.next_trading_day(20261130) == 20261201
    assert calendar.prev_trading_day(20261201) == 20261130
    with pytest.raises(ValueError):
        calendar.next_trading_day(20261231)


def test_calendar_from_rows_and_load(tmp_path) -> None:
    path = tmp_path / "calendar.csv"
    path.write_text("date,trading\n2026-11-30,True\n2026-12-01,False\n2026-12-02,True\n", encoding="utf-8")
    loaded = TradingCalendar.load(path)
    assert loaded.days == (20261130, 20261202)


def test_bar_end_includes_break(clock: BarClock) -> None:
    assert clock.bar_end("c", datetime(2026, 11, 30, 9, 0)) == datetime(2026, 11, 30, 10, 0)
    assert clock.bar_end("c", datetime(2026, 11, 30, 10, 0)) == datetime(2026, 11, 30, 11, 0)
    assert clock.bar_end("c", datetime(2026, 11, 30, 11, 0)) == datetime(2026, 11, 30, 11, 30)
    assert clock.bar_end("c", datetime(2026, 11, 30, 13, 30)) == datetime(2026, 11, 30, 14, 30)
    assert clock.bar_end("c", datetime(2026, 11, 30, 14, 30)) == datetime(2026, 11, 30, 15, 0)


def test_bar_end_none_outside_session(clock: BarClock) -> None:
    assert clock.bar_end("c", datetime(2026, 11, 30, 12, 0)) is None


def test_settle_time_adds_delay(clock: BarClock) -> None:
    assert clock.settle_time("c", datetime(2026, 11, 30, 9, 0)) == datetime(2026, 11, 30, 10, 0, 3)


def test_session_end_and_first_bar(clock: BarClock) -> None:
    assert clock.is_session_end("c", datetime(2026, 11, 30, 11, 0)) is True
    assert clock.is_session_end("c", datetime(2026, 11, 30, 9, 0)) is False
    assert clock.is_session_first_bar("c", datetime(2026, 11, 30, 9, 0)) is True
    assert clock.is_session_first_bar("c", datetime(2026, 11, 30, 10, 0)) is False
    assert clock.is_session_first_bar("c", datetime(2026, 11, 30, 21, 0)) is True


def test_is_trading_and_session_end(clock: BarClock) -> None:
    assert clock.is_trading("c", datetime(2026, 11, 30, 9, 30)) is True
    assert clock.is_trading("c", datetime(2026, 11, 30, 12, 0)) is False
    assert clock.session_end("c", datetime(2026, 11, 30, 9, 30)) == datetime(2026, 11, 30, 10, 15)
    assert clock.session_end("c", datetime(2026, 11, 30, 12, 0)) == datetime(2026, 11, 30, 15, 0)


def test_slots_of_trading_day(clock: BarClock) -> None:
    slots = clock.slots("c", 20261130)
    starts = [start.strftime("%H:%M") for start, _ in slots]
    assert starts == ["21:00", "22:00", "09:00", "10:00", "11:00", "13:30", "14:30"]
    assert slots[0][0].strftime("%Y-%m-%d") == "2026-11-27"  # 夜盘属前一交易日日历日
    assert slots[-1][1] == datetime(2026, 11, 30, 15, 0)


def test_closed_slots_and_bars(clock: BarClock) -> None:
    now = datetime(2026, 11, 30, 11, 31)
    closed = clock.closed_slots("c", now, lookback_days=1)
    starts = [item[0].strftime("%H:%M") for item in closed]
    assert "21:00" in starts and "11:00" in starts
    assert "13:30" not in starts
    assert clock.closed_bars(now, lambda product, start: None) == []


def test_h4_group_windows() -> None:
    assert h4_group(datetime(2026, 11, 30, 21, 30)) == 0
    assert h4_group(datetime(2026, 11, 30, 1, 0)) == 0
    assert h4_group(datetime(2026, 11, 30, 10, 0)) == 1
    assert h4_group(datetime(2026, 11, 30, 14, 0)) == 2
    assert h4_group(datetime(2026, 11, 30, 12, 0)) is None


def test_two_h4_grouping_functions_agree() -> None:
    hours = hours_with_night()
    stamps = [
        "2026-11-30 21:00",
        "2026-11-30 22:00",
        "2026-11-30 09:00",
        "2026-11-30 10:00",
        "2026-11-30 11:00",
        "2026-11-30 13:30",
        "2026-11-30 14:30",
    ]
    window_groups = [h4_group(from_ns(ns(item))) for item in stamps]
    session_groups = [
        bars_module.session_group(from_ns(ns(item)), hours) for item in stamps
    ]
    assert window_groups == session_groups


def test_to_ns_roundtrip() -> None:
    moment = datetime(2026, 11, 30, 21, 0)
    assert datetime(1970, 1, 1, 8, 0) + timedelta(microseconds=to_ns(moment) // 1000) == moment


def test_ns_matches_tqsdk_semantics() -> None:
    """D-06：TqSdk 纳秒时间戳是 Unix epoch（UTC），北京时间需 +8 小时（规则页 K5）。"""
    # 2026-12-01 14:00 北京时间的一根 1H K 线，实测 datetime = 1796104800000000000。
    assert from_ns(1796104800000000000) == datetime(2026, 12, 1, 14, 0)
    assert to_ns(datetime(2026, 12, 1, 14, 0)) == 1796104800000000000
    # 夜盘 21:00 的柱：北京 21:00 = 同一自然日 13:00 UTC。
    assert from_ns(to_ns(datetime(2026, 11, 30, 21, 0))) == datetime(2026, 11, 30, 21, 0)

