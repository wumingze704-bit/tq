"""日线方向（Regime）与"d 的结果作用于 d 之后第一个交易日"对齐。设计 §5.2、§3.6。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from cta.config import RegimeCfg
from cta.regime import DOWN, FLAT, UP, align_to_next_trading_day, regime_for_day, regime_frame


def make_bars(values: np.ndarray) -> pd.DataFrame:
    array = np.asarray(values, dtype=float)
    return pd.DataFrame(
        {
            "high": array + 1.0,
            "low": array - 1.0,
            "close": array,
        },
        index=[20260101 + i for i in range(array.size)],
    )


@pytest.fixture()
def cfg() -> RegimeCfg:
    return RegimeCfg(ema_fast=20, ema_slow=60, slope_lookback=5, atr_period=20, adx_period=14)


def test_uptrend_is_up(cfg: RegimeCfg) -> None:
    bars = make_bars(np.linspace(100.0, 220.0, 160))
    frame = regime_frame(bars, cfg, [0.4])
    assert frame["regime_0.4"].iloc[-1] == UP
    assert np.isfinite(frame["adx_d"].iloc[-1])


def test_downtrend_is_down(cfg: RegimeCfg) -> None:
    bars = make_bars(np.linspace(220.0, 100.0, 160))
    frame = regime_frame(bars, cfg, [0.4])
    assert frame["regime_0.4"].iloc[-1] == DOWN


def test_flat_market_is_flat(cfg: RegimeCfg) -> None:
    bars = make_bars(np.full(160, 150.0))
    frame = regime_frame(bars, cfg, [0.4])
    assert frame["regime_0.4"].iloc[-1] == FLAT


def test_missing_history_is_none_not_flat(cfg: RegimeCfg) -> None:
    """预热不足（EMA60/ATR 尚未形成）不能记为 FLAT，否则 D 与 not_against 会误开仓。"""
    bars = make_bars(np.linspace(100.0, 110.0, 10))
    frame = regime_frame(bars, cfg, [0.4])
    assert frame["regime_0.4"].iloc[-1] is None
    assert frame["regime_0.4"].isna().all()


def test_theta_boundary_more_strict(cfg: RegimeCfg) -> None:
    bars = make_bars(np.linspace(100.0, 220.0, 160))
    loose = regime_frame(bars, cfg, [0.4])
    strict = regime_frame(bars, cfg, [0.6])
    assert loose["slope"].iloc[-1] >= strict["slope"].iloc[-1]


def test_align_to_next_trading_day() -> None:
    values = pd.Series({20261130: UP, 20261201: DOWN, 20261202: FLAT})
    days = [20261130, 20261201, 20261202, 20261203]
    aligned = align_to_next_trading_day(values, days)
    assert list(aligned.index) == [20261201, 20261202, 20261203]
    assert aligned.loc[20261201] == UP
    assert aligned.loc[20261203] == FLAT


def test_regime_for_day_ignores_same_day(cfg: RegimeCfg) -> None:
    updated = pd.DataFrame(
        {"regime_0.4": [UP, DOWN]},
        index=pd.Index([20261130, 20261201], name="trading_day"),
    )
    result = regime_for_day(updated, [0.4], 20261201)
    assert result["regime_0.4"] == UP


def test_regime_for_day_empty_history() -> None:
    updated = pd.DataFrame({"regime_0.4": []}, index=pd.Index([], name="trading_day"))
    assert regime_for_day(updated, [0.4], 20261201)["regime_0.4"] is None
