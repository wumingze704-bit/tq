"""Walk-Forward：折区间、样本外不重叠、边界不越界、扰动取整、年份分类与续跑（设计 §7.4）。"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from backtest.engine import BacktestResult
from backtest.metrics import max_drawdown
from backtest.walkforward import (
    SCALES,
    Fold,
    classify_years,
    execute_walkforward,
    make_folds,
    month_add,
    perturb_direction,
    perturb_value,
    pick_scale,
    sensitivity,
    stitch_equity,
    trend_share,
)


def weekday_days(start: str, end: str) -> list[int]:
    current, last = date.fromisoformat(start), date.fromisoformat(end)
    out: list[int] = []
    while current <= last:
        if current.weekday() < 5:
            out.append(current.year * 10000 + current.month * 100 + current.day)
        current += timedelta(days=1)
    return out


DAYS = weekday_days("2019-01-01", "2024-12-31")


def test_fold_boundaries_and_step() -> None:
    """样本内 24 个月、样本外 6 个月、步长 6 个月（设计 §7.4 第 2 条）。"""
    folds = make_folds(DAYS)
    assert len(folds) >= 4
    first = folds[0]
    assert first.is_start == DAYS[0]
    assert first.is_end == pytest.approx(first.is_end)
    assert first.is_end < month_add(first.is_start, 24)
    assert first.oos_start > first.is_end
    assert first.oos_end < month_add(first.is_start, 30)
    for former, later in zip(folds, folds[1:]):
        expected_start = min(day for day in DAYS if day >= month_add(former.is_start, 6))
        assert later.is_start == expected_start
        assert later.index == former.index + 1
        assert later.is_start <= later.is_end < later.oos_start <= later.oos_end


def test_outer_folds_do_not_overlap() -> None:
    """各折样本外区间互不重叠，且都不越过最后可用交易日。"""
    folds = make_folds(DAYS)
    for former, later in zip(folds, folds[1:]):
        assert later.oos_start > former.oos_end
    assert max(fold.oos_end for fold in folds) <= DAYS[-1]


def test_perturb_rounding_rules() -> None:
    """扰动 = 取值 × (1 ± 20%)，整数四舍五入且至少变化 1（设计 §7.4 第 3 条）。"""
    assert perturb_value(10, 0.2, is_int=True) == 12
    assert perturb_value(10, -0.2, is_int=True) == 8
    assert perturb_value(3, -0.2, is_int=True) == 2
    assert perturb_value(1, 0.2, is_int=True) == 2
    assert perturb_value(1, -0.2, is_int=True) == 1
    assert perturb_value(1.1, 0.2, is_int=False) == pytest.approx(1.32)
    assert perturb_direction("+0.2") == pytest.approx(0.2)
    assert perturb_direction("-") == pytest.approx(-0.2)
    with pytest.raises(ValueError):
        perturb_direction("+0.5")


def test_sensitivity_and_scale_pick() -> None:
    """sensitivity 取各参数 ±20% 的最大相对下降；目标函数选尺度（设计 §7.2、§7.4）。"""
    assert sensitivity(2.0, [1.5, 1.8]) == pytest.approx(0.25)
    assert sensitivity(2.0, [2.5, 2.2]) == pytest.approx(0.0)
    assert sensitivity(0.0, [1.0]) == 0.0
    chosen = pick_scale({"conservative": 2.0, "normal": 1.0, "aggressive": 0.5}, trades=200, sensitivity_value=0.0)
    assert chosen == "conservative"
    assert chosen in SCALES


def test_trend_share_and_year_classification() -> None:
    """`trend_share` 与非 FLAT 占比，按中位数区分趋势年/震荡年（设计 §7.4 第 6 条）。"""
    regimes = {
        "c": {20230101: "UP", 20230102: "FLAT", 20240102: "FLAT", 20240103: "FLAT"},
        "m": {20230101: "DOWN", 20230102: "UP", 20240102: "FLAT", 20240103: "FLAT"},
    }
    shares = trend_share(regimes)
    assert shares[2023] == pytest.approx(3 / 4)
    assert shares[2024] == pytest.approx(0.0)
    labels = classify_years(shares)
    assert labels[2023] == "trend" and labels[2024] == "range"


def test_fold_continuation_reuses_finished_folds(tmp_path, monkeypatch) -> None:
    """已完成的 fold 直接复用（设计 §7.4 第 8 条续跑要求）。"""
    calls: list[tuple[int | None, int]] = []

    def fake_run(cfg, store, strategies, *, cost, data_end, data_start=None, no_universe=False, **kwargs):
        del cfg, store, strategies, cost, no_universe, kwargs
        calls.append((data_start, data_end))
        return BacktestResult(
            trades=[], equity_daily=[{"trading_day": int(data_end), "nav": 1.0, "equity": 30000.0}], stats={}
        )

    monkeypatch.setattr("backtest.engine.run_backtest", fake_run)
    folds = [Fold(0, 20220103, 20231229, 20240102, 20240628)]
    factory = lambda scale: []  # noqa: E731
    first = execute_walkforward(None, None, factory, cost=None, folds=folds, out_dir=tmp_path)
    assert calls  # 第一次运行访问了引擎
    for start, end in calls:
        assert end <= folds[0].oos_end  # 任何一次运行都不越过该折样本外结束日
    cache = tmp_path / "folds" / "fold_0.json"
    assert cache.is_file()
    recorded = json.loads(cache.read_text(encoding="utf-8"))
    calls.clear()
    second = execute_walkforward(None, None, factory, cost=None, folds=folds, out_dir=tmp_path)
    assert calls == []  # 续跑未重新运行引擎
    assert second["folds"][0]["selected_scale"] == recorded["selected_scale"]
    assert first["folds"][0]["selected_scale"] == recorded["selected_scale"]


def test_trials_counted_once_per_run(tmp_path, monkeypatch) -> None:
    """一次 WF 运行比较三档尺度计 3 次试验，与折数无关（设计 §7.4 第 2 条、任务 4 二.3）。"""

    def fake_run(cfg, store, strategies, *, cost, data_end, data_start=None, no_universe=False, **kwargs):
        del cfg, store, strategies, cost, data_start, no_universe, kwargs
        return BacktestResult(
            trades=[], equity_daily=[{"trading_day": int(data_end), "nav": 1.0, "equity": 30000.0}], stats={}
        )

    monkeypatch.setattr("backtest.engine.run_backtest", fake_run)
    folds = [
        Fold(0, 20220103, 20231229, 20240102, 20240628),
        Fold(1, 20220701, 20240628, 20240701, 20241231),
        Fold(2, 20230102, 20241231, 20250102, 20250630),
    ]
    outcome = execute_walkforward(None, None, lambda scale: [], cost=None, folds=folds, out_dir=tmp_path)
    assert outcome["trials"] == 3
    assert SCALES == ("conservative", "normal", "aggressive")


def test_stitched_nav_compounds_across_folds() -> None:
    """折间按折收益复利拼接，折界不重置净值、不产生假回撤（设计 §7.4 第 2 条、D-16）。"""
    folds = [
        {
            "index": 0,
            "equity_daily": [
                {"trading_day": 20240102, "equity": 31000.0, "nav": 1.0},
                {"trading_day": 20240103, "equity": 34100.0, "nav": 1.1},
            ],
        },
        {
            "index": 1,
            "equity_daily": [
                {"trading_day": 20240701, "equity": 31000.0, "nav": 1.0},
                {"trading_day": 20240702, "equity": 29450.0, "nav": 0.95},
            ],
        },
    ]
    stitched = stitch_equity(folds)
    navs = [row["nav"] for row in stitched]
    assert navs == pytest.approx([1.0, 1.1, 1.1, 1.045])
    assert max_drawdown(navs)[0] == pytest.approx(0.05)


def test_stitched_nav_uses_unit_nav_ignoring_deposits() -> None:
    """定投增加 units：拼接用折内单位净值，不用 `equity / 折首权益`（设计 §7.4 第 2 条、D-16）。"""
    folds = [
        {
            "index": 0,
            "equity_daily": [
                {"trading_day": 20240102, "equity": 31000.0, "units": 31000.0, "nav": 1.0},
                {"trading_day": 20240201, "equity": 32000.0, "units": 32000.0, "nav": 1.0},
            ],
        }
    ]
    stitched = stitch_equity(folds)
    assert [row["nav"] for row in stitched] == pytest.approx([1.0, 1.0])
    assert [row["dd"] for row in stitched] == pytest.approx([0.0, 0.0])


def test_fixed_scales_skip_in_sample(tmp_path, monkeypatch) -> None:
    """诊断沿用固定逐折尺度时只跑一次连续样本外，不重复样本内比较（设计 §7.1、§7.4 第 2 条）。"""
    calls: list[tuple[int | None, int, dict]] = []

    def fake_run(cfg, store, strategies, *, cost, data_end, history_start=None, trade_start=None, data_start=None, no_universe=False, scale_plan=None, **kwargs):
        del cfg, store, strategies, cost, history_start, data_start, no_universe, kwargs
        calls.append((trade_start, data_end, dict(scale_plan or {})))
        return BacktestResult(
            trades=[],
            equity_daily=[{"trading_day": int(data_end), "nav": 1.0, "equity": 30000.0}],
            stats={},
        )

    monkeypatch.setattr("backtest.engine.run_backtest", fake_run)
    folds = [
        Fold(0, 20220103, 20231229, 20240102, 20240628),
        Fold(1, 20220701, 20240628, 20240701, 20241231),
    ]
    outcome = execute_walkforward(
        None,
        None,
        lambda scale: [],
        cost=None,
        folds=folds,
        out_dir=tmp_path,
        fixed_scales={0: "normal", 1: "conservative"},
    )
    # 固定尺度不下样本内比较：只有一次整段连续的样本外运行（设计 §7.1）
    assert len(calls) == 1
    assert calls[0][0] == folds[0].oos_start and calls[0][1] == folds[-1].oos_end
    assert calls[0][2] == {folds[0].oos_start: "normal", folds[1].oos_start: "conservative"}
    assert [fold["selected_scale"] for fold in outcome["folds"]] == ["normal", "conservative"]
    assert outcome["folds"][0]["is_calmar"] == {}



def test_continuous_oos_and_scale_plan_keep_state(tmp_path, monkeypatch) -> None:
    """样本外整段连续运行：持仓跨折延续、折边界只换尺度（设计 §7.1、§5.14）。"""
    from backtest.costs import CostModel
    from cta.config import load_research
    from tests.test_engine import (
        OLD, PRODUCT, ScriptedStrategy, bars_frame, day_int, make_store, rolls_frame,
        trading_days,
    )

    cfg = load_research(Path(__file__).resolve().parents[1] / "config")
    days = trading_days(count=40)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    script = {(days_int[12], "09:00"): "ENTRY", (days_int[22], "13:30"): "EXIT"}
    folds = [
        Fold(0, days_int[0], days_int[9], days_int[10], days_int[19]),
        Fold(1, days_int[10], days_int[19], days_int[20], days_int[29]),
    ]
    outcome = execute_walkforward(
        cfg,
        store,
        lambda scale: [ScriptedStrategy(cfg, scale=scale, script=script)],
        cost=CostModel(cfg.costs, "base", store.load_contracts()),
        folds=folds,
        out_dir=tmp_path / "run",
        no_universe=True,
        products=[PRODUCT],
        fixed_scales={0: "normal", 1: "conservative"},
    )
    # 同一笔持仓跨越折边界（折界不重置策略状态、不重新开仓）。
    assert len(outcome["trades"]) == 1
    trade = outcome["trades"][0]
    assert trade["entry_trading_day"] == days_int[12]
    assert trade["exit_trading_day"] == days_int[22]
    # 样本外净值连续覆盖两折，折界处不重置。
    equity_days = [int(row["trading_day"]) for row in outcome["equity_daily"]]
    assert equity_days[0] == folds[0].oos_start and equity_days[-1] == folds[1].oos_end
    assert equity_days == sorted(equity_days)
    assert [fold["selected_scale"] for fold in outcome["folds"]] == ["normal", "conservative"]
    # 交易按入场日归属到第一折。
    assert len(outcome["folds"][0]["trades"]) == 1 and outcome["folds"][1]["trades"] == []


def test_cache_key_change_recomputes(tmp_path, monkeypatch) -> None:
    """缓存键（代码提交 + 配置哈希 + 数据清单哈希）变化即重算（设计 §7.10 P12）。"""
    calls: list[int] = []

    def fake_run(cfg, store, strategies, *, cost, data_end, **kwargs):
        del cfg, store, strategies, cost, kwargs
        calls.append(1)
        return BacktestResult(
            trades=[],
            equity_daily=[{"trading_day": int(data_end), "nav": 1.0, "equity": 30000.0}],
            stats={},
        )

    monkeypatch.setattr("backtest.engine.run_backtest", fake_run)
    folds = [Fold(0, 20220103, 20231229, 20240102, 20240628)]
    common = dict(folds=folds, out_dir=tmp_path / "run", fixed_scales={0: "normal"}, cache_key="k1")
    execute_walkforward(None, None, lambda scale: [], cost=None, **common)
    first = len(calls)
    execute_walkforward(None, None, lambda scale: [], cost=None, **common)
    assert len(calls) == first  # 缓存键一致 → 复用
    execute_walkforward(None, None, lambda scale: [], cost=None, **{**common, "cache_key": "k2"})
    assert len(calls) > first  # 缓存键变化 → 重算
