"""job.py 的行为测试：start 立即返回、status 更新为 done、超时标记为 timeout。"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "job.py"
JOBS = ROOT / "state" / "jobs"
LOGS = ROOT / "logs" / "jobs"


def start_job(name: str, timeout: int, code: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), "start", name, "--timeout", str(timeout),
                           "--", sys.executable, "-c", code],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)


def job_status(name: str) -> dict:
    proc = subprocess.run([sys.executable, str(SCRIPT), "status", name],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip().startswith("{")]
    assert lines, proc.stdout + proc.stderr
    return json.loads(lines[-1])


def wait_status(name: str, wanted: set[str], timeout: float = 90.0) -> dict:
    deadline = time.time() + timeout
    status = job_status(name)
    while time.time() < deadline:
        status = job_status(name)
        if status.get("status") in wanted:
            return status
        time.sleep(0.5)
    raise AssertionError(f"作业 {name} 状态仍为 {status}")


def cleanup(name: str) -> None:
    for path in (JOBS / f"{name}.json", LOGS / f"{name}.log"):
        if path.exists():
            path.unlink()


def test_start_then_done():
    name = f"test_job_ok_{uuid.uuid4().hex[:8]}"
    try:
        proc = start_job(name, 60, "import time;time.sleep(1);print('job-ok')")
        assert proc.returncode == 0, proc.stderr
        status = wait_status(name, {"done", "failed"})
        assert status["status"] == "done", status
        assert status["exit_code"] == 0
        log_path = ROOT / status["log"]
        assert "job-ok" in log_path.read_text(encoding="utf-8")
    finally:
        cleanup(name)


def test_timeout_marked():
    name = f"test_job_timeout_{uuid.uuid4().hex[:8]}"
    try:
        proc = start_job(name, 2, "import time;time.sleep(30)  # rules:allow-sleep")
        assert proc.returncode == 0, proc.stderr
        status = wait_status(name, {"timeout", "failed", "done"})
        assert status["status"] == "timeout", status
        assert status["exit_code"] == 124
    finally:
        cleanup(name)


def test_status_unknown_job_reports_not_found():
    proc = subprocess.run([sys.executable, str(SCRIPT), "status", "no_such_job_xyz"],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0
    assert "not found" in proc.stdout
