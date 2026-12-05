"""回测命令行防护：kind/trials 映射、留出集保护与「样本内选择只用样本内数据」（设计 §7.4）。"""

from __future__ import annotations

import pytest

from backtest.engine import BacktestResult
from backtest.run import (
    KIND_DIAGNOSTIC,
    KIND_HOLDOUT,
    KIND_WF,
    classify_kind,
    perturb_config,
    perturbation_scales,
    resolve_data_end,
    resolve_trials,
)
from backtest.walkforward import SCALES, Fold, execute_walkforward

LEDGER = {
    "data": {
        "snapshot_dir": "data/raw/20261201",
        "research_end": 20260529,
        "holdout": {"start": 20260601, "end": 20261201, "used": False},
    },
    "research": {"rounds": [{"id": "R-H", "status": "pending", "prereg_commit": ""}]},
}


def test_kind_and_trials_mapping() -> None:
    """kind 与 `meta.trials` 映射（任务 3 二.8）。"""
    assert classify_kind(mode="wf", cost="base", round_id="R-A") == (KIND_WF, 1)
    assert classify_kind(mode="wf", cost="stress", round_id="R-A") == (KIND_DIAGNOSTIC, 0)
    assert classify_kind(mode="wf", cost="base", round_id="diag") == (KIND_DIAGNOSTIC, 0)
    assert classify_kind(
        mode="wf", cost="base", round_id="R-A", fold_scales_from="runs/x"
    ) == (KIND_DIAGNOSTIC, 0)
    assert classify_kind(mode="wf", cost="base", round_id="R-A", perturb="N=+0.2") == (KIND_DIAGNOSTIC, 0)
    assert classify_kind(mode="wf", cost="base", round_id="R-A", no_universe=True) == (KIND_DIAGNOSTIC, 0)
    assert classify_kind(mode="holdout", cost="base", round_id="R-H") == (KIND_HOLDOUT, 1)
    assert resolve_trials(KIND_WF, "auto") == 3
    assert resolve_trials(KIND_WF, "normal") == 1
    assert resolve_trials(KIND_DIAGNOSTIC, "auto") == 0
    assert resolve_trials(KIND_HOLDOUT, "selected") == 1


def test_holdout_guards() -> None:
    """不带 `--final`、未预登记或缺 `--frozen` 时不得读取留出集。"""
    assert resolve_data_end(LEDGER, mode="wf", final=False, frozen=None) == (20260529, "research")
    with pytest.raises(ValueError):
        resolve_data_end(LEDGER, mode="holdout", final=False, frozen="frozen/X")
    with pytest.raises(ValueError):
        resolve_data_end(LEDGER, mode="holdout", final=True, frozen=None)
    with pytest.raises(ValueError):
        resolve_data_end(LEDGER, mode="holdout", final=True, frozen="frozen/X")
    with pytest.raises(ValueError):
        resolve_data_end(LEDGER, mode="wf", final=True, frozen=None)
    ready = {
        "data": {
            "research_end": 20260529,
            "holdout": {"start": 20260601, "end": 20261201, "used": True},
        },
        "research": {"rounds": [{"id": "R-H", "status": "in_progress", "prereg_commit": "abc1234"}]},
    }
    assert resolve_data_end(ready, mode="holdout", final=True, frozen="frozen/1") == (20261201, "holdout")
    default = resolve_data_end(ready, mode="wf", final=False, frozen=None)
    assert default == (20260529, "research")  # 不带 --final 时绝不读留出集


def test_walkforward_never_reads_beyond_fold_bounds(monkeypatch) -> None:
    """每折只读该折样本外结束日及之前的数据，样本内选择只用样本内区间（设计 §7.4 第 2 条）。"""
    calls: list[dict] = []

    def fake_run(cfg, store, strategies, *, cost, data_end, history_start=None, trade_start=None, data_start=None, no_universe=False, scale_plan=None, **kwargs):
        del cfg, store, strategies, cost, history_start, no_universe, data_start, kwargs
        calls.append({"start": trade_start, "end": data_end, "plan": dict(scale_plan or {})})
        return BacktestResult(
            trades=[],
            equity_daily=[{"trading_day": int(data_end), "nav": 1.0, "equity": 30000.0}],
            stats={},
        )

    monkeypatch.setattr("backtest.engine.run_backtest", fake_run)
    folds = [
        Fold(0, 20200102, 20211231, 20220104, 20220629),
        Fold(1, 20200701, 20220630, 20220701, 20221230),
    ]
    execute_walkforward(None, None, lambda scale: [], cost=None, folds=folds, out_dir=None)
    # 每折 3 个样本内运行（三档尺度），外加 1 次整段连续的样本外运行（设计 §7.1）
    assert len(calls) == len(folds) * 3 + 1
    for fold in folds:
        inside = [call for call in calls if (call["start"], call["end"]) == (fold.is_start, fold.is_end)]
        assert len(inside) == 3
    outside = [
        call for call in calls
        if (call["start"], call["end"]) == (folds[0].oos_start, folds[-1].oos_end)
    ]
    assert len(outside) == 1
    assert set(outside[0]["plan"]) == {fold.oos_start for fold in folds}
    assert max(call["end"] for call in calls) <= folds[-1].oos_end


def test_perturbation_scales_cover_all_when_scale_not_fixed() -> None:
    """D-18：`--scale selected/auto` 的逐折尺度未知于配置，扰动须覆盖三档同名参数。"""
    assert perturbation_scales("normal") == ["normal"]
    assert perturbation_scales("conservative") == ["conservative"]
    assert perturbation_scales("aggressive") == ["aggressive"]
    assert perturbation_scales("selected") == list(SCALES)
    assert perturbation_scales("auto") == list(SCALES)


def test_perturb_config_changes_every_used_scale_block() -> None:
    """修复前只扰 `normal` 块，实际使用的 conservative/aggressive 块不变，参数平原诊断失效。"""
    raw = {"strategies": {"B": {"params": {scale: {"W": 4} for scale in SCALES}}}}
    body = raw
    for scale in perturbation_scales("selected"):
        body = perturb_config(body, strategy="B", scale=scale, param="W", delta="+0.2")
    assert [body["strategies"]["B"]["params"][scale]["W"] for scale in SCALES] == [5, 5, 5]
    # 原配置不被就地修改
    assert [raw["strategies"]["B"]["params"][scale]["W"] for scale in SCALES] == [4, 4, 4]


def test_perturb_config_keeps_d_rsi_linkage() -> None:
    """设计 §7.4 第 3 条：D 的 RSI 空头阈值 = 100 − 多头阈值，扰动多头阈值时同步联动。"""
    raw = {
        "strategies": {
            "D": {
                "params": {
                    scale: {"rsi_long": 25, "rsi_short": 75, "sigma": 2.2} for scale in SCALES
                }
            }
        }
    }
    up = raw
    down = raw
    for scale in perturbation_scales("selected"):
        up = perturb_config(up, strategy="D", scale=scale, param="rsi_long", delta="+0.2")
        down = perturb_config(down, strategy="D", scale=scale, param="rsi_long", delta="-0.2")
    assert [(up["strategies"]["D"]["params"][scale]["rsi_long"], up["strategies"]["D"]["params"][scale]["rsi_short"])
            for scale in SCALES] == [(30, 70)] * 3
    assert [(down["strategies"]["D"]["params"][scale]["rsi_long"],
             down["strategies"]["D"]["params"][scale]["rsi_short"]) for scale in SCALES] == [(20, 80)] * 3
    # 未扰动参数不受影响
    assert [up["strategies"]["D"]["params"][scale]["sigma"] for scale in SCALES] == [2.2, 2.2, 2.2]



def test_run_main_builds_store_before_cost() -> None:
    """回归 D-23：`backtest.run` 必须先构造 KlineStore 再构造 CostModel（设计 §7.2）。"""
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "backtest.run",
            "--round",
            "diag",
            "--strategies",
            "Z",
            "--scale",
            "normal",
            "--mode",
            "single",
        ],
        cwd=str(root),
        capture_output=True,
        text=True,
        timeout=180,
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    assert "UnboundLocalError" not in output, output
    assert "NameError" not in output, output



def test_run_dir_is_unique_and_fold_start_uses_data(tmp_path) -> None:
    """D-34/D-35 回归：同秒两次运行不得互相覆盖；单次运行的折起点不早于数据起点。"""
    from backtest.run import first_data_day, unique_run_dir

    base = tmp_path / "normal-diagnostic-20261205-101113"
    base.mkdir()
    assert unique_run_dir(base).name == f"{base.name}-2"
    (tmp_path / f"{base.name}-2").mkdir()
    assert unique_run_dir(base).name == f"{base.name}-3"

    equity = [
        {"trading_day": 20160215, "nav": 1.0},
        {"trading_day": 20260529, "nav": 1.1},
    ]
    calendar_days = [20140102, 20140103, 20160215, 20260529]
    assert first_data_day(equity, calendar_days) == 20160215
    assert first_data_day([], calendar_days) == 20140102


def test_allocate_run_dir_is_atomic(tmp_path) -> None:
    """D-54 回归：运行目录必须在开始时原子创建，并发进程同秒启动也不得共用同一目录。"""
    from backtest.run import allocate_run_dir

    base = tmp_path / "normal-diagnostic-20261205-230441"
    first = allocate_run_dir(base)
    assert first == base and first.is_dir()
    # 第二个进程即使算出同一个候选名，也只能改用 -2；目录名不存在"先选后建"的窗口
    second = allocate_run_dir(base)
    assert second.name == f"{base.name}-2" and second.is_dir()
    third = allocate_run_dir(base)
    assert third.name == f"{base.name}-3" and third.is_dir()

