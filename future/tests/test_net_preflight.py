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


def _load_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("net_preflight_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_data_ready_accepts_quote_or_kline():
    """非交易时段 quote 不变，K 线到达同样算连通（D-04）。"""
    module = _load_module()
    assert module.data_ready(True, 0) == "quote"
    assert module.data_ready(True, 5) == "quote"
    assert module.data_ready(False, 5) == "kline"
    assert module.data_ready(False, 0) == ""


def test_settled_rows_filters_padding_and_nan():
    import pandas as pd

    module = _load_module()
    frame = pd.DataFrame({
        "datetime": [0, 1_690_000_000_000_000_000, 1_690_003_600_000_000_000],
        "close": [float("nan"), 3500.0, float("nan")],
    })
    assert module.settled_rows(frame) == 1
    assert module.settled_rows(pd.DataFrame({"datetime": [], "close": []})) == 0
