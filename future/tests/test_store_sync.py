"""K 线库读写、增量拼接与填充行剔除。设计 §3.3、§3.4。"""

from __future__ import annotations

import pandas as pd
import pytest

from cta.clock import TradingCalendar
from cta.data.store import KlineStore
from cta.data.sync import assign_trading_day, merge_bars, sanitize_remote
from tests.fixtures.synth import ns, weekday_calendar


def bars_frame(rows: list[tuple[str, float, float, float, float, int]]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "datetime": ns(moment),
                "trading_day": 0,
                "open": open_,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume,
                "open_oi": 10,
                "close_oi": 11,
            }
            for moment, open_, high, low, close, volume in rows
        ]
    )


def test_atomic_write_and_end_filter(tmp_path) -> None:
    store = KlineStore(tmp_path)
    frame = bars_frame(
        [
            ("2026-11-30 09:00", 10, 11, 9, 10.5, 100),
            ("2026-12-01 09:00", 10.5, 12, 10, 11.5, 120),
            ("2026-12-02 09:00", 11.5, 13, 11, 12.5, 140),
        ]
    )
    frame["trading_day"] = [20261130, 20261201, 20261202]
    store.save_atomic("KQ.m@DCE.c", "1h", frame)
    loaded = store.load("KQ.m@DCE.c", "1h")
    assert len(loaded) == 3
    assert int(loaded["datetime"].iloc[0]) == ns("2026-11-30 09:00")
    assert len(store.load("KQ.m@DCE.c", "1h", end=20261201)) == 2
    assert not list((tmp_path / "kline" / "1h").glob("*.tmp"))
    assert store.load("missing", "1h").empty


def test_append_upserts_same_datetime(tmp_path) -> None:
    from cta.models import Bar

    store = KlineStore(tmp_path)
    bar = Bar(
        product="c",
        period="1h",
        datetime=ns("2026-11-30 09:00"),
        trading_day=20261130,
        open=10.0,
        high=11.0,
        low=9.0,
        close=10.5,
        volume=100,
        open_oi=10,
        close_oi=11,
        contract="DCE.c2501",
    )
    store.append("DCE.c2501", "1h", bar)
    updated = Bar(**{**bar.__dict__, "close": 10.8})
    store.append("DCE.c2501", "1h", updated)
    loaded = store.load("DCE.c2501", "1h")
    assert len(loaded) == 1
    assert loaded["close"].iloc[0] == pytest.approx(10.8)


def test_sanitize_drops_fill_forming_and_nan() -> None:
    frame = bars_frame(
        [
            ("2026-11-30 09:00", 10, 11, 9, 10.5, 100),
            ("2026-11-30 10:00", 10.5, 11.5, 10, float("nan"), 0),
            ("2026-11-30 11:00", 10.5, 11.5, 10, 11.0, 50),
            ("2026-11-30 13:30", 11, 12, 10.5, 11.5, 60),
        ]
    )
    filler = frame.iloc[[0]].copy()  # 启动填充行（datetime=0）
    filler["datetime"] = 0
    frame = pd.concat([filler, frame], ignore_index=True).sort_values("datetime").reset_index(drop=True)
    clean, dropped = sanitize_remote(frame, drop_forming=True)
    assert dropped == 1  # close 为 NaN 的无成交行
    assert len(clean) == 2  # 填充行与最近一根（正在形成）都被剔除
    assert clean["datetime"].min() == ns("2026-11-30 09:00")


def test_sanitize_keeps_last_when_snapshot() -> None:
    frame = bars_frame(
        [
            ("2026-11-30 09:00", 10, 11, 9, 10.5, 100),
            ("2026-11-30 10:00", 10.5, 11.5, 10, 11.0, 50),
        ]
    )
    clean, dropped = sanitize_remote(frame, drop_forming=False)
    assert dropped == 0 and len(clean) == 2


def test_merge_overlap_identical_and_conflict() -> None:
    local = bars_frame(
        [
            ("2026-11-30 09:00", 10, 11, 9, 10.5, 100),
            ("2026-11-30 10:00", 10.5, 11.5, 10, 11.0, 50),
        ]
    )
    local["trading_day"] = [20261130, 20261130]
    same = bars_frame(
        [
            ("2026-11-30 10:00", 10.5, 11.5, 10, 11.0, 50),
            ("2026-11-30 11:00", 11, 12, 10.5, 11.8, 70),
        ]
    )
    merged, dropped, diff_rows, gaps = merge_bars(local, same, drop_forming=False)
    assert len(merged) == 3
    assert diff_rows == 0 and gaps == [] and dropped == 0

    conflict = same.copy()
    conflict.loc[0, "close"] = 11.2
    merged2, _, diff_rows2, gaps2 = merge_bars(local, conflict, drop_forming=False)
    assert diff_rows2 == 1
    assert gaps2 == []
    overwritten = merged2[merged2["datetime"] == ns("2026-11-30 10:00")]
    assert overwritten["close"].iloc[0] == pytest.approx(11.2)  # 以远端为准


def test_merge_detects_gap() -> None:
    local = bars_frame([("2026-11-30 09:00", 10, 11, 9, 10.5, 100)])
    local["trading_day"] = [20261130]
    remote = bars_frame([("2026-12-02 09:00", 12, 13, 11, 12.5, 100)])
    merged, _, _, gaps = merge_bars(local, remote, drop_forming=False)
    assert len(merged) == 2
    assert gaps == [(ns("2026-11-30 09:00"), ns("2026-12-02 09:00"))]


def test_merge_into_empty_local() -> None:
    remote = bars_frame([("2026-11-30 09:00", 10, 11, 9, 10.5, 100)])
    merged, dropped, diff_rows, gaps = merge_bars(pd.DataFrame(), remote, drop_forming=False)
    assert len(merged) == 1 and dropped == 0 and diff_rows == 0 and gaps == []


def test_assign_trading_day_uses_calendar() -> None:
    calendar: TradingCalendar = weekday_calendar("2026-11-02", "2026-12-31")
    frame = bars_frame(
        [
            ("2026-11-30 21:00", 10, 11, 9, 10.5, 100),
            ("2026-12-01 09:00", 10.5, 11.5, 10, 11.0, 50),
        ]
    )
    out = assign_trading_day(frame, calendar.trading_day_of)
    assert list(out["trading_day"]) == [20261201, 20261201]


def test_rolls_roundtrip(tmp_path) -> None:
    store = KlineStore(tmp_path)
    frame = pd.DataFrame({"trading_day": [20261202, 20261201], "contract": ["DCE.c2505", "DCE.c2501"]})
    store.save_rolls("c", frame)
    loaded = store.load_rolls("c")
    assert list(loaded["trading_day"]) == [20261201, 20261202]
    assert store.load_rolls("missing").empty


def test_merge_snapshot_newer_wins_and_counts_diff() -> None:
    """多快照合并（设计 §3.4）：较新快照为准，新增行数与重叠差异行数入报告。"""
    from cta.data.sync import merge_snapshot

    older = bars_frame([("2026-11-30 09:00", 10, 11, 9, 10.5, 100), ("2026-11-30 10:00", 10.5, 11.5, 10, 11.0, 50)])
    older["trading_day"] = [20261130, 20261130]
    newer = bars_frame([("2026-11-30 10:00", 10.5, 11.5, 10, 11.4, 55), ("2026-11-30 11:00", 11, 12, 10.5, 11.8, 70)])
    newer["trading_day"] = [20261130, 20261130]
    result = merge_snapshot(older, newer)
    assert result.added_rows == 1
    assert result.overlap_diff == 1
    assert result.gaps == []
    kept = result.merged[result.merged["datetime"] == ns("2026-11-30 10:00")]
    assert kept["close"].iloc[0] == pytest.approx(11.4)  # 较新快照覆盖旧值
    assert len(result.merged) == 3


