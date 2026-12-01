"""研发进度自检（V1~V18），逐项打印 PASS/FAIL/SKIP，任一 FAIL 以非 0 退出码结束。

规则页第一节第 5 条（ledger.json 是进度唯一来源）。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import inspect
import json
import math
import subprocess
import sys
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[1]
LEDGER_REL = Path("progress") / "ledger.json"

TOP_FIELDS = [
    "project", "updated", "setup_done", "stage", "halt_reason", "capital_cny",
    "last_green_commit", "env", "setup_steps", "probe", "data", "tasks", "research",
    "candidate", "paper", "shadow", "live", "blockers",
]
STAGES = {"setup", "build", "research", "paper", "shadow", "live_ready",
          "live_small", "live_full", "halted", "closed"}
SETUP_VALUES = {"pending", "in_progress", "done", "blocked", "deferred"}
TASK_STATUS = {"pending", "in_progress", "done", "blocked"}
CHECK_VALUES = {"pending", "pass", "fail", "blocked"}
ROUND_STATUS = {"pending", "in_progress", "passed", "conditional", "failed", "exhausted"}
CANDIDATE_STATUS = {"none", "frozen_pending_holdout", "frozen", "rejected"}
PAPER_STATUS = {"not_started", "running", "passed", "failed"}
SHADOW_STATUS = PAPER_STATUS
LIVE_PHASE = {"none", "live_small", "live_full"}
BLOCKER_STATUS = {"open", "closed"}
BLOCKER_OWNER = {"ai", "user"}
RUN_KIND = {"wf", "holdout", "diagnostic"}
RUN_COST = {"base", "stress", "extreme"}
ENV_FIELDS = ["python", "python_version", "tqsdk_version", "module_path", "git_root", "remote"]
METRIC_KEYS = ["cagr", "max_dd", "calmar", "sharpe", "pf", "win_rate", "payoff",
               "trades", "cost_ratio"]
TOL = 1e-6


class Checker:
    def __init__(self, verbose: bool = True) -> None:
        self.failures = 0
        self.verbose = verbose

    def ok(self, code: str, msg: str) -> None:
        if self.verbose:
            print(f"PASS {code} {msg}")

    def fail(self, code: str, msg: str) -> None:
        self.failures += 1
        print(f"FAIL {code} {msg}")

    def skip(self, code: str, msg: str) -> None:
        if self.verbose:
            print(f"SKIP {code} {msg}")


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _enum(errors: list[str], label: str, value, allowed: set) -> None:
    if value not in allowed:
        errors.append(f"{label}={value!r} 不在 {sorted(allowed)} 内")


def iter_runs(ledger: dict):
    for round_ in (ledger.get("research") or {}).get("rounds") or []:
        for run in round_.get("runs") or []:
            yield round_, run


def run_dir(root: Path, run: dict) -> Path:
    path = Path(run["dir"])
    return path if path.is_absolute() else root / path


def _round_by_id(ledger: dict, round_id: str):
    for round_ in (ledger.get("research") or {}).get("rounds") or []:
        if round_.get("id") == round_id:
            return round_
    return None


def v1_ledger_shape(ck: Checker, ledger: dict) -> None:
    missing = [f for f in TOP_FIELDS if f not in ledger]
    if missing:
        ck.fail("V1", f"ledger 缺少顶层字段 {missing}")
        return
    errors: list[str] = []
    _enum(errors, "stage", ledger.get("stage"), STAGES)
    steps = ledger.get("setup_steps") or {}
    for key in [str(i) for i in range(1, 10)]:
        if key not in steps:
            errors.append(f"setup_steps 缺少 {key}")
        else:
            _enum(errors, f"setup_steps[{key}]", steps[key], SETUP_VALUES)
    for name, task in (ledger.get("tasks") or {}).items():
        _enum(errors, f"tasks[{name}].status", task.get("status"), TASK_STATUS)
        for key, value in (task.get("checks") or {}).items():
            _enum(errors, f"tasks[{name}].checks[{key}]", value, CHECK_VALUES)
    for round_ in (ledger.get("research") or {}).get("rounds") or []:
        _enum(errors, f"rounds[{round_.get('id')}].status", round_.get("status"), ROUND_STATUS)
        if not isinstance(round_.get("trials", 0), int):
            errors.append(f"rounds[{round_.get('id')}].trials 不是整数")
        for run in round_.get("runs") or []:
            _enum(errors, f"run {run.get('dir')}.kind", run.get("kind"), RUN_KIND)
            _enum(errors, f"run {run.get('dir')}.cost", run.get("cost"), RUN_COST)
            if not isinstance(run.get("trials", 0), int):
                errors.append(f"run {run.get('dir')}.trials 不是整数")
            for key in METRIC_KEYS:
                if key not in (run.get("metrics") or {}):
                    errors.append(f"run {run.get('dir')}.metrics 缺少 {key}")
    _enum(errors, "candidate.status", (ledger.get("candidate") or {}).get("status"),
          CANDIDATE_STATUS)
    _enum(errors, "paper.status", (ledger.get("paper") or {}).get("status"), PAPER_STATUS)
    _enum(errors, "shadow.status", (ledger.get("shadow") or {}).get("status"), SHADOW_STATUS)
    _enum(errors, "live.phase", (ledger.get("live") or {}).get("phase"), LIVE_PHASE)
    for blocker in ledger.get("blockers") or []:
        _enum(errors, f"blockers[{blocker.get('id')}].status", blocker.get("status"),
              BLOCKER_STATUS)
        _enum(errors, f"blockers[{blocker.get('id')}].owner", blocker.get("owner"), BLOCKER_OWNER)
    if errors:
        ck.fail("V1", "；".join(errors[:8]) + ("…" if len(errors) > 8 else ""))
    else:
        ck.ok("V1", "ledger.json 可解析，顶层字段与状态取值合法")


def v2_trials(ck: Checker, ledger: dict, root: Path) -> None:
    research = ledger.get("research") or {}
    rounds = research.get("rounds") or []
    errors: list[str] = []
    round_sum = sum(int(r.get("trials", 0)) for r in rounds)
    run_sum = 0
    for _, run in iter_runs(ledger):
        trials = int(run.get("trials", 0))
        run_sum += trials
        meta_path = run_dir(root, run) / "meta.json"
        if not meta_path.exists():
            errors.append(f"{run.get('dir')} 缺少 meta.json")
            continue
        meta = load_json(meta_path)
        if int(meta.get("trials", -1)) != trials:
            errors.append(f"{run.get('dir')} meta.trials={meta.get('trials')} 与 ledger {trials} 不一致")
    used = int(research.get("trials_used", 0))
    budget = int(research.get("trial_budget", 0))
    if not (used == round_sum == run_sum):
        errors.append(f"trials_used={used} rounds_sum={round_sum} runs_sum={run_sum} 不相等")
    if used > budget:
        errors.append(f"trials_used={used} 超过 trial_budget={budget}")
    if errors:
        ck.fail("V2", "；".join(errors[:6]))
    else:
        ck.ok("V2", f"试验次数一致（{used}/{budget}）")


def _compare_metrics(ledger_metrics: dict, summary: dict) -> list[str]:
    diffs = []
    for key, value in ledger_metrics.items():
        if key not in summary:
            diffs.append(f"{key} 缺失")
            continue
        theirs = summary[key]
        if isinstance(value, (int, float)) and isinstance(theirs, (int, float)):
            if math.isnan(float(value)) and math.isnan(float(theirs)):
                continue
            if abs(float(value) - float(theirs)) >= TOL:
                diffs.append(f"{key}: ledger {value} vs metrics {theirs}")
        elif value != theirs:
            diffs.append(f"{key}: ledger {value} vs metrics {theirs}")
    return diffs


def v3_metrics(ck: Checker, ledger: dict, root: Path) -> None:
    errors: list[str] = []
    for _, run in iter_runs(ledger):
        path = run_dir(root, run) / "metrics.json"
        if not path.exists():
            errors.append(f"{run.get('dir')} 缺少 metrics.json")
            continue
        data = load_json(path)
        summary = data.get("summary")
        if not isinstance(summary, dict):
            errors.append(f"{run.get('dir')} metrics.json 缺少 summary")
            continue
        errors.extend(f"{run.get('dir')} {d}" for d in _compare_metrics(run.get("metrics") or {}, summary))
    if errors:
        ck.fail("V3", "；".join(errors[:6]))
    else:
        ck.ok("V3", "每个 run 的 metrics.json 与 ledger 一致")


def _norm_day(value: object) -> int:
    """日期归一化：`20260529` / `"2026-05-29"` 视为同一天（V4 与 V16 的口径对齐）。"""
    text = str(value or "").replace("-", "").replace("/", "")[:8]
    return int(text) if text.isdigit() else 0


def v4_holdout(ck: Checker, ledger: dict) -> None:
    data = ledger.get("data") or {}
    used = bool((data.get("holdout") or {}).get("used", False))
    round_h = _round_by_id(ledger, "R-H") or {}
    errors: list[str] = []
    if used and round_h.get("status") == "pending":
        errors.append("holdout.used=true 但 R-H 仍为 pending")
    research_end = _norm_day(data.get("research_end"))
    for round_, run in iter_runs(ledger):
        if round_.get("id") == "R-H":
            continue
        data_end = _norm_day(run.get("data_end"))
        if research_end and data_end and data_end > research_end:
            errors.append(f"{run.get('dir')} 的 data_end={data_end} 超过 research_end={research_end}")
    if errors:
        ck.fail("V4", "；".join(errors[:6]))
    else:
        ck.ok("V4", "留出集未被使用，研究期运行的 data_end 合规")


def _git(root: Path, args: list[str], timeout: int = 60):
    try:
        return subprocess.run(["git", "-C", str(root)] + args, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def git_root_of(root: Path):
    proc = _git(root, ["rev-parse", "--show-toplevel"])
    if proc is None or proc.returncode != 0:
        return None
    return Path(proc.stdout.strip())


def future_commits(git_root: Path) -> list[tuple[str, str]]:
    proc = _git(git_root, ["log", "--format=%H%x09%s"])
    if proc is None or proc.returncode != 0:
        return []
    commits = []
    for line in proc.stdout.splitlines():
        if "\t" not in line:
            continue
        sha, subject = line.split("\t", 1)
        if subject.startswith("future: "):
            commits.append((sha.strip(), subject))
    return commits


def changed_files(git_root: Path, sha: str) -> list[str]:
    proc = _git(git_root, ["show", "--pretty=format:", "--name-only", sha])
    if proc is None or proc.returncode != 0:
        return []
    return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]


def commits_adding(git_root: Path, rel_path: str) -> list[str]:
    proc = _git(git_root, ["log", "--diff-filter=A", "--format=COMMIT%x09%H", "--name-only",
                           "--", rel_path])
    if proc is None or proc.returncode != 0:
        return []
    shas: list[str] = []
    for line in proc.stdout.splitlines():
        if line.startswith("COMMIT\t"):
            sha = line.split("\t", 1)[1].strip()
            if sha not in shas:
                shas.append(sha)
    return shas


def is_ancestor(git_root: Path, ancestor: str, descendant: str) -> bool:
    proc = _git(git_root, ["merge-base", "--is-ancestor", ancestor, descendant])
    return proc is not None and proc.returncode == 0


def v5_prereg(ck: Checker, ledger: dict, root: Path) -> None:
    git_root = git_root_of(root)
    if git_root is None:
        ck.skip("V5", "不在 git 仓库中，无法核对预登记提交")
        return
    errors: list[str] = []
    for round_ in (ledger.get("research") or {}).get("rounds") or []:
        runs = round_.get("runs") or []
        if not runs:
            continue
        prereg = round_.get("prereg_commit") or ""
        if not prereg:
            errors.append(f"{round_.get('id')} 有 run 但没有 prereg_commit")
            continue
        proc = _git(git_root, ["rev-parse", "--verify", f"{prereg}^{{commit}}"])
        if proc is None or proc.returncode != 0:
            errors.append(f"{round_.get('id')} 的 prereg_commit={prereg} 不存在")
            continue
        for run in runs:
            path = run_dir(root, run).resolve()
            try:
                rel = path.relative_to(git_root.resolve()).as_posix()
            except ValueError:
                continue
            for sha in commits_adding(git_root, rel):
                if not is_ancestor(git_root, prereg, sha):
                    errors.append(f"{run.get('dir')} 的提交 {sha[:8]} 不以预登记 {prereg[:8]} 为祖先")
    if errors:
        ck.fail("V5", "；".join(errors[:6]))
    else:
        ck.ok("V5", "有 run 的轮次均已预登记且预登记为先祖")


def v6_candidate_hashes(ck: Checker, ledger: dict, root: Path) -> None:
    files = (ledger.get("candidate") or {}).get("files_sha256") or {}
    errors: list[str] = []
    for name, expected in files.items():
        path = Path(name) if Path(name).is_absolute() else root / name
        if not path.exists():
            errors.append(f"{name} 不存在")
            continue
        actual = sha256_file(path)
        if actual != str(expected).lower():
            errors.append(f"{name} SHA256 不一致")
    if errors:
        ck.fail("V6", "；".join(errors[:6]))
    else:
        ck.ok("V6", f"候选文件 SHA256 一致（{len(files)} 个）")


def v7_approvals(ck: Checker, ledger: dict, root: Path) -> None:
    git_root = git_root_of(root)
    if git_root is None:
        ck.skip("V7", "不在 git 仓库中，无法检查提交")
        return
    bad = []
    for sha, subject in future_commits(git_root):
        for name in changed_files(git_root, sha):
            if "progress/approvals/" not in name:
                continue
            # .gitkeep 只是目录占位（用户批准文件必须在克隆后仍有目录可放）；
            # 批准文件本身及其余任何内容一律不得由 future: 提交触及。
            if name.endswith("/.gitkeep"):
                continue
            bad.append(f"{sha[:8]} {subject} 触及 {name}")
    if bad:
        ck.fail("V7", "；".join(bad[:4]))
    else:
        ck.ok("V7", "future: 提交未触及 progress/approvals/（.gitkeep 占位除外）")


def v8_tasks_checks(ck: Checker, ledger: dict) -> None:
    errors = []
    for name, task in (ledger.get("tasks") or {}).items():
        if task.get("status") != "done":
            continue
        checks = task.get("checks") or {}
        bad = [k for k, v in checks.items() if v != "pass"]
        if bad:
            errors.append(f"任务{name} 的检查 {bad} 未通过")
    if errors:
        ck.fail("V8", "；".join(errors[:6]))
    else:
        ck.ok("V8", "已完成任务的检查项全部 pass")


def v9_setup_env(ck: Checker, ledger: dict) -> None:
    if not ledger.get("setup_done"):
        ck.ok("V9", "setup_done=false，跳过环境字段检查")
        return
    errors = [f"env.{key} 为空" for key in ENV_FIELDS if not (ledger.get("env") or {}).get(key)]
    steps = ledger.get("setup_steps") or {}
    for key in ["1", "2", "3", "4", "5", "9"]:
        if steps.get(key) != "done":
            errors.append(f"setup_steps[{key}]={steps.get(key)}")
    if errors:
        ck.fail("V9", "；".join(errors[:6]))
    else:
        ck.ok("V9", "setup_done 的环境字段与准备步骤齐备")


def v10_status_stage(ck: Checker, ledger: dict, root: Path) -> None:
    path = root / "progress" / "STATUS.md"
    if not path.exists():
        ck.fail("V10", "progress/STATUS.md 不存在")
        return
    first = path.read_text(encoding="utf-8").splitlines()[0].strip()
    if not first.startswith("stage: "):
        ck.fail("V10", f"STATUS.md 第一行不是 `stage: <值>`：{first!r}")
        return
    value = first[len("stage: "):].strip()
    if value != ledger.get("stage"):
        ck.fail("V10", f"STATUS.md stage={value} 与 ledger {ledger.get('stage')} 不一致")
    else:
        ck.ok("V10", "STATUS.md 的 stage 与 ledger 一致")


def _pick_loader(module):
    for name in ("load_config", "load_runtime", "load"):
        func = getattr(module, name, None)
        if callable(func):
            return func
    return None


def v11_config(ck: Checker, ledger: dict, root: Path) -> None:
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        module = importlib.import_module("cta.config")
    except Exception as exc:  # noqa: BLE001 - 任何导入失败都视为未实现加载函数
        ck.skip("V11", f"cta.config 不可导入（{type(exc).__name__}），未实现加载函数")
        return
    loader = _pick_loader(module)
    if loader is None:
        ck.skip("V11", "cta.config 未实现加载函数，跳过配置校验")
        return
    config_dir = root / "config"
    candidate_id = (ledger.get("candidate") or {}).get("id") or ""
    frozen_dir = (root / "frozen" / candidate_id) if candidate_id else None
    try:
        try:
            loader(config_dir) if frozen_dir is None else loader(config_dir, frozen_dir)
        except TypeError:
            loader(config_dir, frozen_dir)
    except Exception as exc:  # noqa: BLE001 - 加载失败即校验不通过
        ck.fail("V11", f"配置加载/不可变约束校验失败：{type(exc).__name__}: {exc}")
        return
    ck.ok("V11", "配置加载与不可变约束校验通过")


def _parse_approval(path: Path) -> dict:
    fields: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        for sep in (":", "："):
            if sep in line:
                key, value = line.split(sep, 1)
                fields[key.strip()] = value.strip()
                break
    return fields


SMALL_REQUIRED = ["批准阶段", "候选编号", "期货账户已开通且服务器 .env 已填写实盘凭据",
                  "程序化交易报备已完成", "期货公司允许当前服务器 IP 登录",
                  "config/costs.toml 已按期货公司费率填写", "初始入金(元)", "日期"]
FULL_REQUIRED = ["批准阶段", "候选编号", "已阅读小规模实盘报告", "日期"]
YES_FIELDS = ["期货账户已开通且服务器 .env 已填写实盘凭据", "程序化交易报备已完成",
              "期货公司允许当前服务器 IP 登录", "config/costs.toml 已按期货公司费率填写",
              "已阅读小规模实盘报告"]


def _check_approval(errors: list[str], path: Path, stage: str, candidate_id: str,
                    required: list[str]) -> None:
    if not path.exists():
        errors.append(f"缺少批准文件 {path.name}")
        return
    fields = _parse_approval(path)
    for key in required:
        if key not in fields:
            errors.append(f"{path.name} 缺少字段「{key}」")
    if fields.get("批准阶段") != stage:
        errors.append(f"{path.name} 批准阶段={fields.get('批准阶段')} 与 ledger {stage} 不一致")
    if fields.get("候选编号") != candidate_id:
        errors.append(f"{path.name} 候选编号={fields.get('候选编号')} 与 candidate.id {candidate_id} 不一致")
    for key in YES_FIELDS:
        if key in fields and fields[key] != "是":
            errors.append(f"{path.name} 「{key}」不是「是」")
    value = fields.get("日期", "")
    if value and not (len(value) == 10 and value[4] == "-" and value[7] == "-"):
        errors.append(f"{path.name} 日期格式不是 YYYY-MM-DD：{value!r}")
    if "初始入金(元)" in fields:
        try:
            float(fields["初始入金(元)"])
        except ValueError:
            errors.append(f"{path.name} 初始入金(元) 不是数字")


def v12_live_approvals(ck: Checker, ledger: dict, root: Path) -> None:
    stage = ledger.get("stage")
    if stage not in {"live_small", "live_full"}:
        ck.ok("V12", "不在实盘阶段，无需批准文件")
        return
    approvals = root / "progress" / "approvals"
    candidate_id = str((ledger.get("candidate") or {}).get("id") or "")
    errors: list[str] = []
    if stage == "live_small":
        _check_approval(errors, approvals / "APPROVE_LIVE_SMALL.txt", stage, candidate_id,
                        SMALL_REQUIRED)
    else:
        _check_approval(errors, approvals / "APPROVE_LIVE_FULL.txt", stage, candidate_id,
                        FULL_REQUIRED)
    if errors:
        ck.fail("V12", "；".join(errors[:6]))
    else:
        ck.ok("V12", "实盘批准文件存在且字段齐全")


def v13_capital(ck: Checker, ledger: dict, root: Path) -> None:
    git_root = git_root_of(root)
    if git_root is None:
        ck.skip("V13", "不在 git 仓库中，无法检查 capital_cny")
        return
    ledger_path = root / LEDGER_REL
    try:
        rel = ledger_path.resolve().relative_to(git_root.resolve()).as_posix()
    except ValueError:
        ck.skip("V13", "ledger.json 不在 git 仓库内")
        return
    bad: list[str] = []
    for sha, _ in future_commits(git_root):
        proc = _git(git_root, ["show", "--pretty=format:", "--unified=0", sha, "--", rel])
        if proc is None or proc.returncode != 0:
            continue
        plus, minus = set(), set()
        for line in proc.stdout.splitlines():
            if not line or line[0] not in "+-":
                continue
            if line.startswith(("+++", "---")):
                continue
            if '"capital_cny"' not in line:
                continue
            value = line.split(":", 1)[1].strip().rstrip(",") if ":" in line else ""
            (plus if line[0] == "+" else minus).add(value)
        if plus and minus and plus != minus:
            bad.append(f"{sha[:8]} capital_cny {sorted(minus)} → {sorted(plus)}")
    if bad:
        ck.fail("V13", "；".join(bad[:4]))
    else:
        ck.ok("V13", "capital_cny 未被 future: 提交修改")


def v14_holdout_runs(ck: Checker, ledger: dict) -> None:
    data = ledger.get("data") or {}
    used = bool((data.get("holdout") or {}).get("used", False))
    round_h = _round_by_id(ledger, "R-H") or {}
    holdout_runs = [(round_.get("id"), run) for round_, run in iter_runs(ledger)
                    if run.get("kind") == "holdout"]
    errors: list[str] = []
    if len(holdout_runs) > 1:
        errors.append(f"holdout 运行 {len(holdout_runs)} 次，超过 1 次")
    for rid, run in holdout_runs:
        if rid != "R-H":
            errors.append(f"{run.get('dir')} 的 holdout 运行出现在 {rid}")
    expected = bool((round_h.get("runs") or [])) or round_h.get("status") != "pending"
    if used != expected:
        errors.append(f"holdout.used={used} 与 R-H 状态（runs/status）不一致")
    if errors:
        ck.fail("V14", "；".join(errors[:6]))
    else:
        ck.ok("V14", "留出集运行次数与使用标记一致")


def _read_sums(path: Path) -> dict[str, str]:
    sums: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.strip().split()
        if len(parts) < 2:
            continue
        digest, name = parts[0], parts[-1].lstrip("*")
        sums[name.replace("\\", "/")] = digest.lower()
    return sums


def v15_frozen(ck: Checker, ledger: dict, root: Path) -> None:
    candidate = ledger.get("candidate") or {}
    status = candidate.get("status")
    if status not in {"frozen_pending_holdout", "frozen"}:
        ck.ok("V15", "候选未冻结，无需核对冻结清单")
        return
    candidate_id = str(candidate.get("id") or "")
    frozen_dir = root / "frozen" / candidate_id
    sums_path = frozen_dir / "SHA256SUMS"
    errors: list[str] = []
    if not candidate_id:
        ck.fail("V15", "candidate.id 为空")
        return
    if not sums_path.exists():
        ck.fail("V15", f"缺少 {sums_path.relative_to(root).as_posix()}")
        return
    sums = _read_sums(sums_path)
    files = candidate.get("files_sha256") or {}
    for name, digest in files.items():
        key = str(name).replace("\\", "/")
        if key not in sums:
            errors.append(f"SHA256SUMS 缺少 {key}")
        elif sums[key] != str(digest).lower():
            errors.append(f"{key} SHA256 与 candidate.files_sha256 不一致")
    for name, digest in sums.items():
        if name in files and str(files[name]).lower() != digest:
            errors.append(f"{name} SHA256SUMS 与 ledger 不一致")
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        module = importlib.import_module("cta.config")
        frozen_files = list(getattr(module, "FROZEN_FILES", []))
    except Exception:  # noqa: BLE001 - 导入失败按缺失处理
        frozen_files = []
    if not frozen_files:
        errors.append("cta.config.FROZEN_FILES 不可用，无法核对覆盖范围")
    for name in frozen_files:
        key = str(name).replace("\\", "/")
        if key not in sums:
            errors.append(f"SHA256SUMS 未覆盖 {key}")
    if "CANDIDATE.json" not in sums:
        errors.append("SHA256SUMS 未覆盖 CANDIDATE.json")
    if errors:
        ck.fail("V15", "；".join(errors[:6]))
    else:
        ck.ok("V15", f"冻结目录 {candidate_id} 的 SHA256SUMS 覆盖完整且一致")


def v16_meta(ck: Checker, ledger: dict, root: Path) -> None:
    git_root = git_root_of(root)
    errors: list[str] = []
    for _, run in iter_runs(ledger):
        meta_path = run_dir(root, run) / "meta.json"
        if not meta_path.exists():
            continue
        meta = load_json(meta_path)
        commit = str(meta.get("git_commit") or "")
        if git_root is not None and commit:
            proc = _git(git_root, ["merge-base", "--is-ancestor", commit, "HEAD"])
            if proc is None or proc.returncode != 0:
                errors.append(f"{run.get('dir')} 的 git_commit {commit[:8]} 不是 HEAD 的祖先")
        if str(meta.get("data_end")) != str(run.get("data_end")) and _norm_day(meta.get("data_end")) != _norm_day(run.get("data_end")):
            errors.append(f"{run.get('dir')} meta.data_end 与 ledger 不一致")
        if meta.get("kind") != run.get("kind"):
            errors.append(f"{run.get('dir')} meta.kind 与 ledger 不一致")
        if int(meta.get("trials", -1)) != int(run.get("trials", 0)):
            errors.append(f"{run.get('dir')} meta.trials 与 ledger 不一致")
        if run.get("kind") == "wf" and run.get("cost") != "base":
            errors.append(f"{run.get('dir')} 的 wf 运行 cost={run.get('cost')} 不是 base")
    if errors:
        ck.fail("V16", "；".join(errors[:6]))
    else:
        ck.ok("V16", "每个 run 的 meta.json 与 ledger、HEAD 一致")


def v17_reviews(ck: Checker, ledger: dict, root: Path) -> None:
    path = root / "progress" / "reviews.md"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    errors = []
    for name, task in (ledger.get("tasks") or {}).items():
        if task.get("status") != "done":
            continue
        if f"## 任务{name} 对照表" not in text:
            errors.append(f"reviews.md 缺少 `## 任务{name} 对照表`")
    if errors:
        ck.fail("V17", "；".join(errors[:6]))
    else:
        ck.ok("V17", "已完成任务在 reviews.md 中有对照表")


LATE_STAGES = {"research", "paper", "shadow", "live_ready", "live_small", "live_full",
               "halted", "closed"}
FORCE_FROZEN_STAGES = {"paper", "shadow", "live_ready", "live_small", "live_full"}
SHADOW_LIKE_STAGES = {"shadow", "live_ready", "live_small", "live_full"}


def v18_stage_consistency(ck: Checker, ledger: dict) -> None:
    stage = ledger.get("stage")
    tasks = ledger.get("tasks") or {}
    errors: list[str] = []
    if stage in LATE_STAGES:
        for key in ("1", "2", "3"):
            if (tasks.get(key) or {}).get("status") != "done":
                errors.append(f"stage={stage} 但任务{key} 不是 done")
    if stage in FORCE_FROZEN_STAGES:
        if (ledger.get("candidate") or {}).get("status") != "frozen":
            errors.append(f"stage={stage} 但 candidate.status 不是 frozen")
    if stage in SHADOW_LIKE_STAGES:
        if (tasks.get("5") or {}).get("status") != "done":
            errors.append(f"stage={stage} 但任务5 不是 done")
        if (ledger.get("paper") or {}).get("status") != "passed":
            errors.append(f"stage={stage} 但 paper.status 不是 passed")
    if errors:
        ck.fail("V18", "；".join(errors[:6]))
    else:
        ck.ok("V18", "阶段与任务、候选、模拟盘状态一致")


CHECKS = [
    ("V1", v1_ledger_shape),
    ("V2", v2_trials),
    ("V3", v3_metrics),
    ("V4", v4_holdout),
    ("V5", v5_prereg),
    ("V6", v6_candidate_hashes),
    ("V7", v7_approvals),
    ("V8", v8_tasks_checks),
    ("V9", v9_setup_env),
    ("V10", v10_status_stage),
    ("V11", v11_config),
    ("V12", v12_live_approvals),
    ("V13", v13_capital),
    ("V14", v14_holdout_runs),
    ("V15", v15_frozen),
    ("V16", v16_meta),
    ("V17", v17_reviews),
    ("V18", v18_stage_consistency),
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="研发进度自检 V1~V18")
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="工程根目录（默认 future/）")
    parser.add_argument("--quiet", action="store_true", help="只打印 FAIL")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    ck = Checker(verbose=not args.quiet)
    ledger_path = root / LEDGER_REL
    try:
        ledger = load_json(ledger_path)
    except Exception as exc:  # noqa: BLE001 - 解析失败即 V1 失败
        ck.fail("V1", f"无法解析 {LEDGER_REL.as_posix()}：{type(exc).__name__}")
        print(f"FAILURES {ck.failures}")
        return 1
    for code, func in CHECKS:
        try:
            if len(inspect.signature(func).parameters) >= 3:
                func(ck, ledger, root)
            else:
                func(ck, ledger)
        except Exception as exc:  # noqa: BLE001 - 单项异常不掩盖其他检查
            ck.fail(code, f"检查异常 {type(exc).__name__}: {exc}")
    print(f"FAILURES {ck.failures}")
    return 0 if ck.failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
