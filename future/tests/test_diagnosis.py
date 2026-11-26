"""R3 诊断模块的手算测试（`cnfut/backtest/diagnosis.py`）。

口径要求（`docs/research/R3.md` §6）：
* 远期标准化收益 `z = forward_ret / (σ60·√H)`，与 `research_core.rank_ic` 同一算法；
* 成交腿分解必须能对账：`capital + 净额合计 + 未平仓盯市 == 引擎最后权益`。
下面每个用例都能用四则运算核对到 1e-9。
"""

import math

import numpy as np
import pandas as pd
import pytest

from cnfut.backtest.diagnosis import (decompose_trades, forward_z, leg_daily_stats,
                                      rank_ic_series, summarize_legs, yearly_stats)


def frame(rows):
    """rows: (product, trade_date, P, sigma60)"""
    return pd.DataFrame(rows, columns=["product", "trade_date", "P", "sigma60"])


# ---------------------------------------------------------------- 远期收益与 IC
def test_forward_z_hand_calc():
    days = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    data = frame([("aa", days[0], 1.00, 0.10), ("aa", days[1], 1.10, 0.10),
                  ("aa", days[2], 1.21, 0.10)])
    z = forward_z(data, horizon=1)
    assert z.iloc[0] == pytest.approx(1.0, abs=1e-12)     # +10% / (0.10·√1)
    assert z.iloc[1] == pytest.approx(1.0, abs=1e-12)
    assert math.isnan(z.iloc[2])                          # 最后一根没有 H 日后的价格


def test_rank_ic_series_perfect_rank_is_one():
    days = pd.to_datetime(["2024-01-02", "2024-01-03"])
    rows = []
    for step in range(5):                                  # 5 个品种，z 与 score 同序
        rows.append((f"p{step}", days[0], 1.0, 1.0))
        rows.append((f"p{step}", days[1], 1.0 + step, 1.0))
    data = frame(rows)
    data["score"] = data["product"].str.replace("p", "").astype(int)
    series = rank_ic_series(data, "score", horizon=1)
    assert len(series) == 1                                # 只有 d0 有完整远期收益
    assert series.iloc[0] == pytest.approx(1.0, abs=1e-12)


def test_rank_ic_series_skips_thin_cross_sections():
    days = pd.to_datetime(["2024-01-02", "2024-01-03"])
    data = frame([("aa", days[0], 1.0, 1.0), ("aa", days[1], 1.1, 1.0),
                  ("bb", days[0], 1.0, 1.0), ("bb", days[1], 1.2, 1.0)])
    data["score"] = [0, 0, 1, 1]
    assert len(rank_ic_series(data, "score", horizon=1, min_names=4)) == 0


def test_yearly_stats_groups_by_calendar_year():
    index = pd.to_datetime(["2018-03-01", "2018-03-02", "2019-03-01"])
    series = pd.Series([0.10, 0.10, 0.20], index=index)
    table = yearly_stats(series, lag=10)
    assert list(table["year"]) == [2018, 2019]
    assert list(table["days"]) == [2, 1]
    assert table.loc[0, "mean"] == pytest.approx(0.10, abs=1e-12)
    assert table.loc[1, "mean"] == pytest.approx(0.20, abs=1e-12)
    assert math.isnan(table.loc[0, "nw_t"])               # 常数序列方差为 0 → nan


# ---------------------------------------------------------------- 多空腿（信号层）
def leg_frame():
    days = pd.to_datetime(["2024-01-02", "2024-01-03"])
    rows = []
    for step in range(6):                                  # 6 个品种恰好满足 min_pool_size
        rows.append((f"p{step}", days[0], 1.0, 1.0))
        rows.append((f"p{step}", days[1], 1.0 + step, 1.0))
    data = frame(rows)
    data["score"] = data["product"].str.replace("p", "").astype(float)
    # 方向门控与策略一致：高分品种做多、低分品种做空（否则空头候选集为空）
    data["tsm_sign"] = np.where(data["score"] >= 3.0, 1.0, -1.0)
    data["atr_pts"] = 1.0
    return data


def test_leg_daily_stats_picks_top_and_bottom():
    data = leg_frame()
    daily = leg_daily_stats(data, "score", horizon=1, long_q=0.30, short_q=0.30,
                            min_pool_size=6, min_names=2, require_atr=False)
    assert len(daily) == 1
    row = daily.iloc[0]
    # 6 个品种的 pct 为 1/6…1：多头 = 前 30%（pct≥0.7）→ p4、p5，z=4、5
    assert row["long_n"] == 2
    assert row["long_z"] == pytest.approx(4.5, abs=1e-12)
    assert row["long_ic"] == pytest.approx(1.0, abs=1e-12)
    # 空头 = 后 30%（pct≤0.3）→ 只有 p0（pct=1/6），z=0
    assert row["short_n"] == 1
    assert row["short_neg_z"] == pytest.approx(0.0, abs=1e-12)


def test_summarize_legs_has_all_and_yearly_rows():
    data = leg_frame()
    daily = leg_daily_stats(data, "score", horizon=1, min_pool_size=6,
                            min_names=2, require_atr=False)
    table = summarize_legs(daily, lag=1)
    assert set(table["leg"]) == {"long", "short"}
    assert set(table["period"]) == {"all", "2024"}
    assert table.query("leg == 'long' and period == 'all'")["mean_z"].iloc[0] == pytest.approx(4.5)


# ---------------------------------------------------------------- 成交腿（实际盈亏）
def trade_row(day, symbol, side, lots, price, fee=0.0, status="成交"):
    return {"trade_date": pd.Timestamp(day), "symbol": symbol, "side": side,
            "lots": lots, "price": price, "fee": fee, "status": status}


def test_decompose_long_round_trip_reconciles():
    trades = pd.DataFrame([
        trade_row("2024-01-02", "SHFE.aa2401", "买开", 1, 101.0, 1.0),
        trade_row("2024-01-03", "SHFE.aa2401", "卖平", 1, 105.0, 1.0),
    ])
    result = decompose_trades(trades, {"SHFE.aa2401": 10.0}, {}, capital=20000.0,
                              engine_final_equity=20038.0)
    long_leg = result["legs"]["long"]
    assert long_leg["gross"] == pytest.approx(40.0, abs=1e-9)     # (105-101)·10
    assert long_leg["fees"] == pytest.approx(2.0, abs=1e-9)
    assert long_leg["net"] == pytest.approx(38.0, abs=1e-9)
    assert long_leg["closed"] == 1 and long_leg["wins"] == 1
    assert result["legs"]["short"]["net"] == pytest.approx(0.0, abs=1e-9)
    assert result["reconcile"]["diff"] == pytest.approx(0.0, abs=1e-9)
    assert result["reconcile"]["ok"] is True


def test_decompose_average_entry_on_add_then_partial_close():
    trades = pd.DataFrame([
        trade_row("2024-01-02", "SHFE.aa2401", "买开", 1, 100.0),
        trade_row("2024-01-03", "SHFE.aa2401", "买开", 1, 110.0),
        trade_row("2024-01-04", "SHFE.aa2401", "卖平", 1, 120.0),
    ])
    result = decompose_trades(trades, {"SHFE.aa2401": 10.0}, {"SHFE.aa2401": 130.0},
                              capital=20000.0)
    # 均价 (100+110)/2 = 105 → 实现 (120-105)·10 = 150；剩 1 手按 130 盯市 +250
    assert result["legs"]["long"]["gross"] == pytest.approx(150.0, abs=1e-9)
    assert result["legs"]["long"]["open_mtm"] == pytest.approx(250.0, abs=1e-9)
    assert result["legs"]["long"]["open_lots"] == 1
    assert result["reconcile"]["computed_equity"] == pytest.approx(20000.0 + 150.0 + 250.0,
                                                                  abs=1e-9)


def test_decompose_short_leg_and_open_mtm_reconcile():
    trades = pd.DataFrame([
        trade_row("2024-01-02", "DCE.bb2401", "卖开", -1, 100.0, 0.5),
        trade_row("2024-01-03", "DCE.bb2401", "买平", 1, 90.0, 0.5),
        trade_row("2024-01-03", "DCE.bb2401", "买开", 1, 50.0, 0.5),
    ])
    result = decompose_trades(trades, {"DCE.bb2401": 10.0}, {"DCE.bb2401": 55.0},
                              capital=20000.0, engine_final_equity=20148.5)
    short_leg = result["legs"]["short"]
    assert short_leg["gross"] == pytest.approx(100.0, abs=1e-9)   # (100-90)·10
    assert short_leg["net"] == pytest.approx(99.0, abs=1e-9)
    assert short_leg["closed"] == 1 and short_leg["wins"] == 1
    assert result["legs"]["long"]["net"] == pytest.approx(-0.5, abs=1e-9)
    assert result["legs"]["long"]["open_mtm"] == pytest.approx(50.0, abs=1e-9)
    assert result["reconcile"]["computed_equity"] == pytest.approx(20148.5, abs=1e-9)
    assert result["reconcile"]["ok"] is True


def test_decompose_skips_blocked_and_unmatched_closes():
    trades = pd.DataFrame([
        trade_row("2024-01-02", "SHFE.aa2401", "买开", 1, np.nan, 0.0, status="涨停无法买入"),
        trade_row("2024-01-03", "SHFE.aa2401", "卖平", 1, 105.0, 1.0),
    ])
    result = decompose_trades(trades, {"SHFE.aa2401": 10.0}, {}, capital=20000.0)
    assert result["skipped"]["blocked"] == 1
    assert result["skipped"]["no_position"] == 1
    assert result["legs"]["long"]["closed"] == 0
    assert len(result["anomalies"]) == 1

