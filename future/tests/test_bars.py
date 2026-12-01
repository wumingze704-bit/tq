"""H4/1D 合成与数据质量校验。设计 §3.6、§3.7。"""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest

from cta.data import bars as bars_module
from tests.fixtures.synth import ns


def one_hour_frame() -> pd.DataFrame:
    rows = [
        ("2026-11-30 21:00", 100, 102, 99, 101, 10),
        ("2026-11-30 22:00", 101, 103, 100, 102, 20),
        ("2026-12-01 09:00", 102, 104, 101, 103, 30),
        ("2026-12-01 10:00", 103, 105, 102, 104, 40),
        ("2026-12-01 11:00", 104, 106, 103, 105, 50),
        ("2026-12-01 13:30", 105, 107, 104, 106, 60),
        ("2026-12-01 14:30", 106, 108, 105, 107, 70),
    ]
    frame = pd.DataFrame(
        [
            {
                "datetime": ns(moment),
                "trading_day": 20261201,
                "open": float(open_),
                "high": float(high),
                "low": float(low),
                "close": float(close),
                "volume": volume,
                "open_oi": 1000,
                "close_oi": 1100,
                "contract": "DCE.c2501",
            }
            for moment, open_, high, low, close, volume in rows
        ]
    )
    return frame


def test_resample_h4_groups_by_window() -> None:
    frame = one_hour_frame()
    h4 = bars_module.resample_h4(frame)
    assert len(h4) == 3
    assert list(h4["period"]) == ["h4", "h4", "h4"]
    night = h4.iloc[0]
    assert night["open"] == pytest.approx(100) and night["close"] == pytest.approx(102)
    assert night["volume"] == 30
    assert int(night["datetime"]) == ns("2026-11-30 21:00")
    morning = h4.iloc[1]
    assert morning["open"] == pytest.approx(102) and morning["close"] == pytest.approx(105)
    assert morning["high"] == pytest.approx(106) and morning["volume"] == 120
    afternoon = h4.iloc[2]
    assert afternoon["open"] == pytest.approx(105) and afternoon["volume"] == 130


def test_resample_h4_with_session_group() -> None:
    from cta.data.bars import session_group
    from tests.fixtures.synth import hours_with_night

    hours = hours_with_night()
    frame = one_hour_frame()
    h4 = bars_module.resample_h4(frame, lambda moment: session_group(moment, hours))
    assert len(h4) == 3


def test_resample_1d_aggregates_by_trading_day() -> None:
    frame = one_hour_frame()
    daily = bars_module.resample_1d(frame)
    assert len(daily) == 1
    row = daily.iloc[0]
    assert int(row["datetime"]) == ns("2026-12-01 00:00")
    assert row["open"] == pytest.approx(100)
    assert row["close"] == pytest.approx(107)
    assert row["high"] == pytest.approx(108)
    assert row["low"] == pytest.approx(99)
    assert row["volume"] == 280
    assert row["contract"] == "DCE.c2501"


def test_validate_price_rules() -> None:
    frame = one_hour_frame()
    frame.loc[0, "low"] = 200.0
    report = bars_module.validate_bars(frame)
    assert report.ok is False
    assert report.by_rule("价格合法")


def test_validate_raw_positive_only() -> None:
    frame = one_hour_frame()
    frame.loc[0, ["open", "high", "low", "close"]] = [5.0, 5.0, -5.0, 5.0]
    raw = bars_module.validate_bars(frame, is_adjusted=False)
    assert raw.ok is False
    assert any(issue.level == "reject" for issue in raw.issues)
    adjusted = bars_module.validate_bars(frame, is_adjusted=True)
    assert not any(issue.level == "reject" for issue in adjusted.issues)


def test_validate_monotonic() -> None:
    frame = one_hour_frame()
    frame.loc[1, "datetime"] = frame.loc[0, "datetime"]
    report = bars_module.validate_bars(frame)
    assert "时间单调" in {issue.rule for issue in report.issues}
    assert report.ok is False


def test_validate_session_membership_drops() -> None:
    frame = one_hour_frame()
    sessions = [(datetime(2026, 12, 1, 9, 0), datetime(2026, 12, 1, 15, 0))]
    report = bars_module.validate_bars(frame, sessions=sessions)
    rows = report.by_rule("时段合法")
    assert len(rows) == 2  # 两根夜盘 K 线不在给定的日盘时段内
    assert report.ok is True


def test_validate_spike_marks() -> None:
    frame = one_hour_frame()
    frame["close"] = [100.0, 100.0, 100.0, 100.0, 120.0, 120.0, 120.0]
    frame["high"] = frame["close"] + 1
    frame["open"] = frame["close"]
    frame["low"] = frame["close"] - 1
    report = bars_module.validate_bars(frame, limit_pct=0.05)
    assert report.by_rule("异常跳变")


def test_validate_zero_volume_streak() -> None:
    frame = one_hour_frame()
    frame.loc[0:2, "volume"] = 0
    report = bars_module.validate_bars(frame)
    assert set(report.by_rule("零成交")) >= {0, 1, 2}


def test_check_adjusted_consistency_detects_tick_error() -> None:
    adjusted = pd.DataFrame(
        {"datetime": [1, 2], "close": [101.0, 102.0], "adj": [10.0, 10.0]}
    )
    real = pd.DataFrame({"datetime": [1, 2], "close": [91.0, 92.5]})
    worst = bars_module.check_adjusted_consistency(adjusted, real, price_tick=0.5)
    assert worst == pytest.approx(1.0)  # 0.5 的偏差 = 1 跳


def test_check_adjusted_consistency_exact_match() -> None:
    adjusted = pd.DataFrame({"datetime": [1], "close": [101.0], "adj": [10.0]})
    real = pd.DataFrame({"datetime": [1], "close": [91.0]})
    assert bars_module.check_adjusted_consistency(adjusted, real, price_tick=0.5) == 0.0
