"""V1~V18 自检脚本的样例测试：全过的情况与各条 FAIL 的情况。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "verify_progress.py"

METRICS = {"cagr": 0.31, "max_dd": 0.18, "calmar": 1.72, "sharpe": 1.1, "pf": 1.4,
           "win_rate": 0.36, "payoff": 2.1, "trades": 120, "cost_ratio": 0.2, "exp_r": 0.5}

COSTS_BROKER = """[broker]
name = "徽商期货"
fee_ratio = 0.0001
fee_floor = "exchange"
close_today_mult = 3.0
margin_add = 0.01

[default]
slip_entry_ticks = 1
"""


def base_ledger(stage: str = "build") -> dict:
    return {
        "project": "cta-futures",
        "schema_version": 2,
        "updated": "2026-12-03",
        "setup_done": False,
        "stage": stage,
        "halt_reason": "",
        "capital_cny": 30000,
        "last_green_commit": "",
        "env": {"python": "p", "python_version": "3.11.9", "tqsdk_version": "3.10.6",
                "module_path": "m", "git_root": "g", "remote": "r"},
        "date_format": "整数 YYYYMMDD",
        "setup_steps": {"1": "done", "2": "done", "3": "done", "4": "done", "5": "done",
                        "6": "pending", "7": "pending", "8": "pending", "9": "pending"},
        "probe": {"file": "", "date": "", "items": {}, "products_file": ""},
        "data": {"snapshot_dirs": [], "snapshot_end": 0, "products": [],
                 "research_start": 0, "research_end": 20240628,
                 "holdout_min_start": 0, "holdout_retry_after": 0,
                 "holdout": {"start": 0, "end": 0, "used": False}},
        "migration": {"from_schema": 0, "commit": "", "date": "", "done": True,
                      "pending_checks": []},
        "audit": {"date": "", "head": "", "verdict": "none", "file": "", "open_defects": []},
        "tasks": {
            "1": {"name": "基础与数据层", "status": "pending", "checks": {}},
            "2": {"name": "风控与组合", "status": "pending", "checks": {}},
            "3": {"name": "回测引擎", "status": "pending", "checks": {}},
            "4": {"name": "策略实现", "status": "pending", "checks": {}},
            "5": {"name": "实盘工程与本地模拟", "status": "pending", "checks": {}},
        },
        "research": {
            "generation": 2,
            "trial_budget": 100,
            "trials_used": 0,
            "archive": [],
            "rounds": [
                {"id": "R-A", "strategy": "A", "batch": 1, "status": "pending", "trials": 0,
                 "prereg_commit": "", "selected_scale": "", "runs": []},
                {"id": "R-H", "strategy": "holdout", "batch": 5, "status": "pending", "trials": 0,
                 "prereg_commit": "", "selected_scale": "", "runs": []},
            ],
        },
        "candidate": {"id": "", "status": "none", "conditional": False, "files_sha256": {}},
        "paper": {"status": "not_started", "start": "", "trading_days": 0, "pid_file": "",
                  "signal_match": None, "drills": {}},
        "shadow": {"status": "not_started", "target": "", "start": "", "trading_days": 0,
                   "trades": 0, "egress_ip": "", "image_built": "", "commit": "",
                   "max_recover_s": None, "max_stop_delay_s": None,
                   "signal_match": None, "avg_slippage_excess_ticks": None,
                   "disconnects_per_day": None},
        "live": {"phase": "none", "small_start": "", "small_trading_days": 0, "full_start": "",
                 "nav": None, "peak_nav": None, "dd": None},
        "blockers": [],
    }


def write_project(tmp_path: Path, ledger: dict, extra_files: dict[str, str] | None = None) -> Path:
    (tmp_path / "progress").mkdir(parents=True, exist_ok=True)
    (tmp_path / "progress" / "ledger.json").write_text(
        json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
    (tmp_path / "progress" / "STATUS.md").write_text(f"stage: {ledger['stage']}\n", encoding="utf-8")
    (tmp_path / "progress" / "reviews.md").write_text("# 复核与缺陷记录（只追加）\n", encoding="utf-8")
    for name, content in (extra_files or {}).items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return tmp_path


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t",
                           *args], capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def init_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True)


def commit_all(root: Path, message: str) -> str:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)
    return git(root, "rev-parse", "HEAD")


def write_run(root: Path, rel: str, data_end: str = "2024-06-28", commit: str = "",
              trials: int = 3, sanity: str = "PASS") -> None:
    path = root / rel
    path.mkdir(parents=True, exist_ok=True)
    (path / "metrics.json").write_text(json.dumps(
        {"summary": dict(METRICS), "groups": {}, "meta": {}}, ensure_ascii=False), encoding="utf-8")
    (path / "meta.json").write_text(json.dumps(
        {"git_commit": commit, "data_end": data_end, "kind": "wf", "trials": trials,
         "cost": "base"}, ensure_ascii=False), encoding="utf-8")
    (path / "sanity.json").write_text(json.dumps(
        {"verdict": sanity, "items": {}}, ensure_ascii=False), encoding="utf-8")


def run_verify(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), "--root", str(root)],
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


def fail_codes(proc: subprocess.CompletedProcess) -> set[str]:
    return {line.split()[1] for line in proc.stdout.splitlines() if line.startswith("FAIL ")}


def make_run_fixture(tmp_path: Path) -> Path:
    """建一个带 1 个合法 run 的工程：先预登记提交，再运行提交。"""
    ledger = base_ledger()
    write_project(tmp_path, ledger, {"config/costs.toml": COSTS_BROKER})
    init_repo(tmp_path)
    prereg = commit_all(tmp_path, "future: 预登记 R-A")
    write_run(tmp_path, "runs/R-A/normal-wf-1", commit=prereg)
    run = {"dir": "runs/R-A/normal-wf-1", "scale": "normal", "kind": "wf", "cost": "base",
           "data_end": "2024-06-28", "trials": 3, "gen": 2, "sanity": "PASS",
           "metrics": dict(METRICS), "pass": True}
    ledger["research"]["trials_used"] = 3
    ledger["research"]["rounds"][0].update({
        "status": "in_progress", "trials": 3, "prereg_commit": prereg, "runs": [run]})
    (tmp_path / "progress" / "ledger.json").write_text(
        json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
    commit_all(tmp_path, "future: R-A 运行")
    return tmp_path


def test_all_pass(tmp_path):
    root = make_run_fixture(tmp_path)
    proc = run_verify(root)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert fail_codes(proc) == set()


def _edit_ledger(root: Path, mutate) -> None:
    path = root / "progress" / "ledger.json"
    ledger = json.loads(path.read_text(encoding="utf-8"))
    mutate(ledger)
    path.write_text(json.dumps(ledger, ensure_ascii=False), encoding="utf-8")


def test_v2_trials_mismatch(tmp_path):
    root = make_run_fixture(tmp_path)
    _edit_ledger(root, lambda d: d["research"].__setitem__("trials_used", 4))
    proc = run_verify(root)
    assert "V2" in fail_codes(proc), proc.stdout


def test_v3_metrics_mismatch(tmp_path):
    root = make_run_fixture(tmp_path)
    path = root / "runs" / "R-A" / "normal-wf-1" / "metrics.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["summary"]["cagr"] = 0.99
    path.write_text(json.dumps(data), encoding="utf-8")
    proc = run_verify(root)
    assert "V3" in fail_codes(proc), proc.stdout


def test_v4_data_end_beyond_research_end(tmp_path):
    root = make_run_fixture(tmp_path)
    _edit_ledger(root, lambda d: d["research"]["rounds"][0]["runs"][0].__setitem__(
        "data_end", "2025-01-01"))
    proc = run_verify(root)
    assert "V4" in fail_codes(proc), proc.stdout


def test_v5_missing_prereg(tmp_path):
    root = make_run_fixture(tmp_path)
    _edit_ledger(root, lambda d: d["research"]["rounds"][0].__setitem__("prereg_commit", ""))
    proc = run_verify(root)
    assert "V5" in fail_codes(proc), proc.stdout


def test_v7_approvals_touched(tmp_path):
    write_project(tmp_path, base_ledger())
    init_repo(tmp_path)
    path = tmp_path / "progress" / "approvals" / "APPROVE_LIVE_SMALL.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("批准阶段: live_small\n", encoding="utf-8")
    commit_all(tmp_path, "future: 写入批准文件")
    proc = run_verify(tmp_path)
    assert "V7" in fail_codes(proc), proc.stdout


def test_v7_gitkeep_placeholder_allowed(tmp_path):
    write_project(tmp_path, base_ledger())
    path = tmp_path / "progress" / "approvals" / ".gitkeep"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# 目录占位\n", encoding="utf-8")
    init_repo(tmp_path)
    commit_all(tmp_path, "future: 建进度目录")
    proc = run_verify(tmp_path)
    assert "V7" not in fail_codes(proc), proc.stdout


def test_v11_loader_failure(tmp_path):
    write_project(tmp_path, base_ledger(), {
        "cta/__init__.py": "",
        "cta/config.py": "def load_config(path):\n    raise ValueError('越界')\n",
    })
    proc = run_verify(tmp_path)
    assert "V11" in fail_codes(proc), proc.stdout


def test_v12_live_approval_missing(tmp_path):
    ledger = base_ledger(stage="live_small")
    ledger["candidate"]["id"] = "C1"
    write_project(tmp_path, ledger)
    proc = run_verify(tmp_path)
    assert "V12" in fail_codes(proc), proc.stdout


def test_v13_capital_changed(tmp_path):
    write_project(tmp_path, base_ledger())
    init_repo(tmp_path)
    commit_all(tmp_path, "future: 初始化进度系统")
    _edit_ledger(tmp_path, lambda d: d.__setitem__("capital_cny", 40000))
    commit_all(tmp_path, "future: 调整本金")
    proc = run_verify(tmp_path)
    assert "V13" in fail_codes(proc), proc.stdout


def test_v14_holdout_used_but_pending(tmp_path):
    write_project(tmp_path, base_ledger())
    _edit_ledger(tmp_path, lambda d: d["data"]["holdout"].__setitem__("used", True))
    proc = run_verify(tmp_path)
    assert "V14" in fail_codes(proc), proc.stdout


def test_v15_frozen_without_sums(tmp_path):
    ledger = base_ledger()
    ledger["candidate"].update({"id": "C1", "status": "frozen"})
    write_project(tmp_path, ledger)
    proc = run_verify(tmp_path)
    assert "V15" in fail_codes(proc), proc.stdout


def test_v18_stage_requires_tasks(tmp_path):
    write_project(tmp_path, base_ledger(stage="research"))
    proc = run_verify(tmp_path)
    assert "V18" in fail_codes(proc), proc.stdout


def test_v19_current_run_requires_gen2(tmp_path):
    root = make_run_fixture(tmp_path)
    _edit_ledger(root, lambda d: d["research"]["rounds"][0]["runs"][0].__setitem__("gen", 1))
    proc = run_verify(root)
    assert "V19" in fail_codes(proc), proc.stdout


def test_v19_void_run_may_be_gen1(tmp_path):
    root = make_run_fixture(tmp_path)
    def mutate(d):
        run = d["research"]["rounds"][0]["runs"][0]
        run["gen"] = 1
        run["void"] = "D-99"
    _edit_ledger(root, mutate)
    proc = run_verify(root)
    assert "V19" not in fail_codes(proc), proc.stdout


def test_v20_missing_sanity(tmp_path):
    root = make_run_fixture(tmp_path)
    (root / "runs" / "R-A" / "normal-wf-1" / "sanity.json").unlink()
    proc = run_verify(root)
    assert "V20" in fail_codes(proc), proc.stdout


def test_v20_sanity_fail_verdict(tmp_path):
    root = make_run_fixture(tmp_path)
    path = root / "runs" / "R-A" / "normal-wf-1" / "sanity.json"
    path.write_text(json.dumps({"verdict": "FAIL", "items": {}}), encoding="utf-8")
    _edit_ledger(root, lambda d: d["research"]["rounds"][0]["runs"][0].__setitem__("sanity", "FAIL"))
    proc = run_verify(root)
    assert "V20" in fail_codes(proc), proc.stdout


def test_v21_broker_changed(tmp_path):
    root = make_run_fixture(tmp_path)
    path = root / "config" / "costs.toml"
    path.write_text(COSTS_BROKER.replace("margin_add = 0.01", "margin_add = 0.02"),
                    encoding="utf-8")
    proc = run_verify(root)
    assert "V21" in fail_codes(proc), proc.stdout


def test_v21_pending_outputs_pending(tmp_path):
    """pending_checks 中的 V21 输出 PENDING 且不影响退出码（M 第 6 步第 2 条）。"""
    root = make_run_fixture(tmp_path)
    path = root / "config" / "costs.toml"
    path.write_text(COSTS_BROKER.replace("margin_add = 0.01", "margin_add = 0.02"),
                    encoding="utf-8")
    _edit_ledger(root, lambda d: d["migration"].__setitem__(
        "pending_checks", [{"check": "V21", "owner_task": "1", "owner_check": "c8"}]))
    proc = run_verify(root)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PENDING V21" in proc.stdout, proc.stdout


def test_v22_audit_pass_requires_ancestor(tmp_path):
    root = make_run_fixture(tmp_path)
    _edit_ledger(root, lambda d: d["audit"].update(
        {"verdict": "PASS", "head": "0" * 40, "file": "progress/audits/none.md"}))
    proc = run_verify(root)
    assert "V22" in fail_codes(proc), proc.stdout


def test_v23_owner_check_passed_must_be_removed(tmp_path):
    root = make_run_fixture(tmp_path)
    def mutate(d):
        d["tasks"]["1"]["checks"]["c8"] = "pass"
        d["migration"]["pending_checks"] = [
            {"check": "V21", "owner_task": "1", "owner_check": "c8"}]
    _edit_ledger(root, mutate)
    proc = run_verify(root)
    assert "V23" in fail_codes(proc), proc.stdout
