"""fold 缓存键一致性：写折文件与 S7 的期望键必须同一口径（设计 §7.3 S7、§7.10 P12；D-65）。"""

from __future__ import annotations

import json
from pathlib import Path

from backtest.costs import CostModel
from backtest.run import collect_fold_cache
from backtest.sanity import evaluate_run
from backtest.walkforward import Fold, execute_walkforward, fold_cache_key
from cta.config import load_research
from tests.test_engine import (
    OLD,
    PRODUCT,
    ScriptedStrategy,
    bars_frame,
    day_int,
    make_store,
    rolls_frame,
    trading_days,
)

CFG = load_research(Path(__file__).resolve().parents[1] / "config")


def _run_minimal_wf(tmp_path):
    """跑一个固定尺度、无信号的最小 wf，返回 (store, 运行目录)。"""
    days = trading_days(count=12)
    days_int = [day_int(day) for day in days]
    store = make_store(tmp_path, {OLD: bars_frame(days, OLD)}, rolls_frame(days))
    folds = [Fold(0, days_int[0], days_int[4], days_int[5], days_int[9])]
    out = tmp_path / "run"
    execute_walkforward(
        CFG,
        store,
        lambda scale: [ScriptedStrategy(CFG, scale=scale, script={})],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        folds=folds,
        out_dir=out,
        no_universe=True,
        products=[PRODUCT],
        fixed_scales={0: "normal"},
    )
    return store, out


def test_fold_file_key_matches_run_expected_key(tmp_path) -> None:
    """折文件内的 cache_key 必须等于 backtest.run 计算的 S7 期望键（D-65：曾因缺预热后缀不一致）。"""
    store, out = _run_minimal_wf(tmp_path)
    body = json.loads((out / "folds" / "fold_0.json").read_text(encoding="utf-8"))
    assert body["cache_key"] == fold_cache_key(CFG, store, [PRODUCT])
    # 样本内预热天数是键的一部分（D-63）：换一个预热天数必须得到不同的键。
    assert fold_cache_key(CFG, store, [PRODUCT], 100) != body["cache_key"]


def test_s7_passes_for_fresh_fold_cache(tmp_path) -> None:
    """刚产出的折文件在 S7 下必须判 PASS，不得因键口径不同误判为「不一致仍被复用」（D-65）。"""
    store, out = _run_minimal_wf(tmp_path)
    entries = collect_fold_cache(out / "folds", CFG, store, [PRODUCT])
    assert entries and all(item["cache_key"] == item["expected"] for item in entries)
    result = evaluate_run(
        data_end=20261231,
        trades=[],
        equity_daily=[{"trading_day": 20260105, "nav": 1.0, "equity": 30000.0, "active": 0}],
        fold_cache=entries,
    )
    assert result["items"]["S7"]["status"] == "PASS"
    assert result["verdict"] != "FAIL"


def test_s7_still_flags_stale_key(tmp_path) -> None:
    """真正陈旧的折文件（键不同）仍必须判 S7 FAIL——修复不能把检查放宽成永真。"""
    store, out = _run_minimal_wf(tmp_path)
    entries = collect_fold_cache(out / "folds", CFG, store, [PRODUCT])
    stale = [dict(entries[0], cache_key="stale-key")]
    result = evaluate_run(
        data_end=20261231,
        trades=[],
        equity_daily=[{"trading_day": 20260105, "nav": 1.0, "equity": 30000.0, "active": 0}],
        fold_cache=stale,
    )
    assert result["items"]["S7"]["status"] == "FAIL"
    assert result["verdict"] == "FAIL"
