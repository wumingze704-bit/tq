"""指标：手算样例、无未来函数（截断不变性）与平移不变性。设计 §3.6、§5.1–§5.6。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from cta import indicators


def test_sma_hand_example() -> None:
    out = indicators.sma([1, 2, 3, 4, 5], 3)
    assert np.isnan(out.iloc[0]) and np.isnan(out.iloc[1])
    assert list(out.iloc[2:]) == [2.0, 3.0, 4.0]


def test_ema_hand_example() -> None:
    out = indicators.ema([1, 2, 3, 4, 5], 3)
    assert np.isnan(out.iloc[1])
    assert out.iloc[2] == pytest.approx(2.25)
    assert out.iloc[3] == pytest.approx(3.125)
    assert out.iloc[4] == pytest.approx(4.0625)


def test_atr_wilder_hand_example() -> None:
    high = pd.Series([10.0, 11.0, 12.0])
    low = pd.Series([9.0, 10.0, 11.0])
    close = pd.Series([9.5, 10.5, 11.5])
    atr = indicators.atr_wilder(high, low, close, 2)
    assert np.isnan(atr.iloc[0])
    assert atr.iloc[1] == pytest.approx(1.25)
    assert atr.iloc[2] == pytest.approx(1.375)


def test_donchian_excludes_current_bar() -> None:
    upper, lower, mid = indicators.donchian([1.0, 5.0, 2.0], [0.0, 4.0, 1.0], 2)
    assert np.isnan(upper.iloc[1])
    assert upper.iloc[2] == pytest.approx(5.0)
    assert lower.iloc[2] == pytest.approx(0.0)
    assert mid.iloc[2] == pytest.approx(2.5)


def test_bollinger_and_bbw() -> None:
    upper, mid, lower = indicators.bollinger([1.0, 2.0, 3.0, 4.0, 5.0], 3, 2.0)
    assert mid.iloc[2] == pytest.approx(2.0)
    std = np.sqrt(2.0 / 3.0)
    assert upper.iloc[2] == pytest.approx(2.0 + 2.0 * std)
    width = indicators.bbw(pd.Series([3.0]), pd.Series([2.0]), pd.Series([1.0]), pd.Series([2.0]))
    assert width.iloc[0] == pytest.approx(1.0)
    adjusted = indicators.bbw(pd.Series([3.0]), pd.Series([2.0]), pd.Series([1.0]), pd.Series([1.0]))
    assert adjusted.iloc[0] == pytest.approx(2.0)


def test_bbw_rank_hand_example() -> None:
    rank = indicators.bbw_rank([1.0, 2.0, 3.0, 2.0, 1.0], 3)
    assert np.isnan(rank.iloc[1])
    assert rank.iloc[2] == pytest.approx(1.0)
    assert rank.iloc[3] == pytest.approx(2.0 / 3.0)
    assert rank.iloc[4] == pytest.approx(1.0 / 3.0)


def test_rsi_directions() -> None:
    rising = indicators.rsi(list(range(1, 40)), 14)
    assert rising.iloc[-1] == pytest.approx(100.0)
    falling = indicators.rsi(list(range(40, 1, -1)), 14)
    assert falling.iloc[-1] == pytest.approx(0.0, abs=1e-9)


def test_adx_bounds() -> None:
    close = pd.Series(np.linspace(100, 200, 120))
    high = close + 1.0
    low = close - 1.0
    values = indicators.adx(high, low, close, 14)
    assert np.isnan(values.iloc[20])
    assert 0.0 <= values.iloc[-1] <= 100.0


def test_vol_ratio_slot_and_exclusion() -> None:
    days = [20261101 + i for i in range(15)]
    rows = []
    for index, day in enumerate(days):
        rows.append({"volume": 100.0 + index, "slot": "09:00", "trading_day": day})
    frame = pd.DataFrame(rows)
    ratio = indicators.vol_ratio(frame["volume"], frame["slot"], frame["trading_day"])
    # 第 10 个交易日起样本 ≥ 10；当日样本不含自己
    assert np.isnan(ratio.iloc[9])
    expected = frame["volume"].iloc[10] / frame["volume"].iloc[0:10].mean()
    assert ratio.iloc[10] == pytest.approx(expected)


def test_vol_ratio_small_sample_is_nan() -> None:
    frame = pd.DataFrame(
        {
            "volume": [100.0] * 5,
            "slot": ["09:00"] * 5,
            "trading_day": [20261101 + i for i in range(5)],
        }
    )
    ratio = indicators.vol_ratio(frame["volume"], frame["slot"], frame["trading_day"])
    assert ratio.isna().all()


def sample_frame(rows: int = 400, shift: float = 0.0) -> pd.DataFrame:
    rng = np.random.default_rng(11)
    close = 1000.0 + np.cumsum(rng.normal(0, 5, rows)) + shift
    high = close + rng.uniform(1, 5, rows)
    low = close - rng.uniform(1, 5, rows)
    open_ = close - rng.uniform(-1, 1, rows)
    volume = rng.integers(100, 1000, rows).astype(float)
    return pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "slot": ["09:00" if i % 2 == 0 else "10:00" for i in range(rows)],
            "trading_day": [20260101 + (i // 2) for i in range(rows)],
        }
    )


def compute_all(frame: pd.DataFrame, price_shift: float = 0.0) -> dict[str, pd.Series]:
    upper, mid, lower = indicators.donchian(frame["high"], frame["low"], 20)
    b_up, b_mid, b_low = indicators.bollinger(frame["close"], 20, 2.0)
    atr = indicators.atr_wilder(frame["high"], frame["low"], frame["close"], 20)
    real_mid = b_mid - price_shift  # BBW 分母用真实价格（设计 §3.5 第 7 条）
    return {
        "sma": indicators.sma(frame["close"], 20),
        "ema": indicators.ema(frame["close"], 20),
        "atr": atr,
        "donchian_upper": upper,
        "donchian_lower": lower,
        "boll_up": b_up,
        "boll_low": b_low,
        "bbw": indicators.bbw(b_up, b_mid, b_low, real_mid),
        "bbw_rank": indicators.bbw_rank(indicators.bbw(b_up, b_mid, b_low, real_mid), 50),
        "adx": indicators.adx(frame["high"], frame["low"], frame["close"], 14),
        "rsi": indicators.rsi(frame["close"], 14),
        "vol_ratio": indicators.vol_ratio(frame["volume"], frame["slot"], frame["trading_day"]),
    }


def test_no_future_function_truncation_invariance() -> None:
    frame = sample_frame()
    full = compute_all(frame)
    truncated = compute_all(frame.iloc[:-10])
    for name, series in full.items():
        np.testing.assert_allclose(
            series.iloc[:-10].to_numpy(dtype=float),
            truncated[name].to_numpy(dtype=float),
            equal_nan=True,
            err_msg=name,
        )


def test_shift_invariance_under_price_offset() -> None:
    frame = sample_frame(shift=0.0)
    shifted = frame.copy()
    for column in ("open", "high", "low", "close"):
        shifted[column] = shifted[column] + 1000.0
    base = compute_all(frame)
    moved = compute_all(shifted, price_shift=1000.0)
    np.testing.assert_allclose(base["atr"].to_numpy(float), moved["atr"].to_numpy(float), equal_nan=True)
    np.testing.assert_allclose(base["adx"].to_numpy(float), moved["adx"].to_numpy(float), equal_nan=True)
    np.testing.assert_allclose(base["rsi"].to_numpy(float), moved["rsi"].to_numpy(float), equal_nan=True)
    np.testing.assert_allclose(base["bbw"].to_numpy(float), moved["bbw"].to_numpy(float), equal_nan=True)
    np.testing.assert_allclose(base["bbw_rank"].to_numpy(float), moved["bbw_rank"].to_numpy(float), equal_nan=True)
    base_width = (base["donchian_upper"] - base["donchian_lower"]).to_numpy(float)
    moved_width = (moved["donchian_upper"] - moved["donchian_lower"]).to_numpy(float)
    np.testing.assert_allclose(base_width, moved_width, equal_nan=True)


def test_keltner_band_width_uses_atr() -> None:
    frame = sample_frame()
    up, mid, low = indicators.keltner(frame["high"], frame["low"], frame["close"], 20, 20, 1.5)
    atr = indicators.atr_wilder(frame["high"], frame["low"], frame["close"], 20)
    np.testing.assert_allclose(
        (up - low).to_numpy(float), (3.0 * atr).to_numpy(float), equal_nan=True
    )

