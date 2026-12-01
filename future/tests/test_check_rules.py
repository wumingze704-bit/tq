"""R1~R16 规则扫描脚本的样例测试：干净工程不报错，每条规则都能报 FAIL。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_rules.py"

CASES = [
    ("R1", "cta/x.py", "def f(api):\n    return api.get_kline_data_series('rb')\n"),
    ("R3", "cta/x.py", "def f(api):\n    return TargetPosTask(api, 'x')\n"),
    ("R4", "cta/x.py", "def f(api):\n    return api.get_kline_serial('KQ.m@SHFE.rb', 3600, 9000)\n"),
    ("R6", "scripts/x.py", "TQ_AUTH_PASSWORD = 'abc'\n"),
    ("R8", "cta/x.py", "def f(api):\n    api.wait_update()\n"),
    ("R9", "cta/x.py",
     "def f(api):\n    while True:\n        q = api.get_quote('KQ.m@SHFE.rb')\n"
     "        api.wait_update(deadline=1)\n"),
    ("R10", "cta/strategies/s.py", "def f(df):\n    return df.iloc[-1]\n"),
    ("R11", "cta/x.py",
     "def g(order):\n    if order.status == 'FINISHED':\n        return True\n"),
    ("R12", "cta/app.py", "def f():\n    return TqSim()\n"),
    ("R13", "cta/broker/tq.py",
     "def f(api):\n    return api.insert_order('KQ.m@SHFE.rb', 'BUY', 'OPEN', 1)\n"),
    ("R14", "scripts/x.py", "import os\nos.system('pkill python')\n"),
    ("R15", "cta/x.py", "def f(api):\n    return api.get_kline_serial('KQ.m@SHFE.rb', 1800, 8000)\n"),
]


def run_check(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), "--root", str(root)],
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


def write(root: Path, rel: str, code: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(code, encoding="utf-8")


@pytest.mark.parametrize("rule,rel,code", CASES)
def test_rule_reports_fail(tmp_path, rule, rel, code):
    write(tmp_path, rel, code)
    proc = run_check(tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert f"FAIL {rule} " in proc.stdout, proc.stdout


def test_clean_tree_passes(tmp_path):
    write(tmp_path, "cta/x.py", "def f(x):\n    return x + 1\n")
    write(tmp_path, "backtest/run.py", "def main():\n    return 0\n")
    write(tmp_path, "scripts/x.py", "print('ok')\n")
    proc = run_check(tmp_path)
    assert proc.returncode == 0, proc.stdout
    assert "FAIL " not in proc.stdout


def test_allowed_account_usage_passes(tmp_path):
    write(tmp_path, "cta/broker/tq.py", "def f():\n    return TqSim()\n")
    write(tmp_path, "scripts/snapshot_raw.py", "def f(api):\n    return api.get_quote('KQ.m@SHFE.rb')\n")
    proc = run_check(tmp_path)
    assert proc.returncode == 0, proc.stdout


def test_probe_exemptions_pass(tmp_path):
    write(tmp_path, "scripts/probe_tqsdk.py",
          "def f(api):\n    status = api.get_trading_status('SHFE.rb2410')  # rules:allow-probe\n"
          "    while True:\n        api.get_quote('KQ.m@SHFE.rb')  # rules:allow-loop-subscribe\n"
          "        api.wait_update(deadline=1)\n")
    proc = run_check(tmp_path)
    assert proc.returncode == 0, proc.stdout


def test_scenario_insert_order_is_not_r12(tmp_path):
    """TqScenario 试算下单不是真实委托（设计 §3.1），不得触发 R12。"""
    write(tmp_path, "scripts/probe_tqsdk.py",
          "def f(trial, symbol):\n"
          "    return trial.scenario_insert_order(symbol, 'BUY', 'OPEN', 1, 100.0)\n")
    proc = run_check(tmp_path)
    assert proc.returncode == 0, proc.stdout
    assert "FAIL R12" not in proc.stdout
