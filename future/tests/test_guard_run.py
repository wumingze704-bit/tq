"""guard_run 的行为测试：超时返回 124、子进程被结束、正常退出码原样返回。"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "guard_run.py"


def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, text=True, errors="replace").stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_timeout_returns_124_and_kills_child(tmp_path):
    marker = tmp_path / "child.pid"
    code = ("import os, sys, time;"
            "open(sys.argv[1], 'w').write(str(os.getpid()));"
            "time.sleep(30)  # rules:allow-sleep")
    started = time.time()
    proc = subprocess.run([sys.executable, str(SCRIPT), "--timeout", "2", "--",
                           sys.executable, "-c", code, str(marker)],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    elapsed = time.time() - started
    assert proc.returncode == 124, proc.stdout + proc.stderr
    assert "TIMEOUT 2" in proc.stdout
    assert elapsed < 30
    pid = int(marker.read_text(encoding="utf-8").strip())
    for _ in range(25):
        if not pid_alive(pid):
            break
        time.sleep(0.2)
    assert not pid_alive(pid), f"子进程 {pid} 仍在运行"


def test_child_exit_code_passthrough():
    proc = subprocess.run([sys.executable, str(SCRIPT), "--timeout", "30", "--",
                           sys.executable, "-c", "raise SystemExit(3)"],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 3


def test_missing_command_returns_2():
    proc = subprocess.run([sys.executable, str(SCRIPT), "--timeout", "5"],
                          capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert proc.returncode == 2
