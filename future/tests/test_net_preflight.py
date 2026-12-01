"""net_preflight 的离线测试：凭据缺失时 30 秒内以退出码 2 结束，且不打印凭据。"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "net_preflight.py"


def test_missing_credentials_exits_2_without_leaking():
    env = {key: value for key, value in os.environ.items()
           if key not in {"TQ_AUTH_USER", "TQ_AUTH_PASSWORD"}}
    started = time.time()
    proc = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60, env=env)
    elapsed = time.time() - started
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert elapsed < 30
    output = proc.stdout + proc.stderr
    assert "=" not in output.replace("TQ_AUTH_USER / TQ_AUTH_PASSWORD", ""), output
    for key in ("TQ_AUTH_USER", "TQ_AUTH_PASSWORD"):
        assert f"{key}=" not in output
