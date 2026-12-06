"""部署侧脚本与容器文件自检：心跳健康检查、流水一致性导出、本机进程守护、Dockerfile 与 compose。

设计 §6.3（本地状态持久化与恢复）、§6.6（云服务器部署方案：Dockerfile、docker-compose.yml、
守护与运维、环境变量）。全部用例离线运行，不连接 TqSdk。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from cta.state import Journal
from scripts import export_journal, healthcheck, supervise

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- 心跳健康检查


def test_healthcheck_missing_heartbeat(tmp_path: Path) -> None:
    healthy, detail = healthcheck.check(tmp_path)
    assert healthy is False
    assert "不存在" in detail
    assert healthcheck.main(["--state-dir", str(tmp_path)]) == 1


def test_healthcheck_fresh_heartbeat(tmp_path: Path) -> None:
    beat = tmp_path / "heartbeat"
    beat.write_text(json.dumps({"time": int(time.time() * 1e9), "trading_day": 20261204}), encoding="utf-8")
    healthy, detail = healthcheck.check(tmp_path)
    assert healthy is True, detail
    assert healthcheck.main(["--state-dir", str(tmp_path)]) == 0


def test_healthcheck_stale_heartbeat(tmp_path: Path) -> None:
    beat = tmp_path / "heartbeat"
    stamp = time.time() - 120.0
    beat.write_text(json.dumps({"time": int(stamp * 1e9)}), encoding="utf-8")
    healthy, detail = healthcheck.check(tmp_path, max_age=90.0)
    assert healthy is False
    assert "90" in detail
    assert healthcheck.main(["--state-dir", str(tmp_path), "--max-age", "90"]) == 1


def test_healthcheck_future_stamp_is_unhealthy(tmp_path: Path) -> None:
    """心跳时间在未来（时钟回拨或异常写入）判为不健康（设计 §6.6）。"""

    beat = tmp_path / "heartbeat"
    beat.write_text(json.dumps({"time": int((time.time() + 600.0) * 1e9)}), encoding="utf-8")
    healthy, detail = healthcheck.check(tmp_path)
    assert healthy is False
    assert "未来" in detail


# ---------------------------------------------------------------- 流水一致性导出


def test_export_journal_snapshot(tmp_path: Path) -> None:
    source = tmp_path / "journal.sqlite"
    with Journal(source) as journal:
        journal.append_event(time=1, level="INFO", type="TEST", detail="hello")
        journal.append_event(time=2, level="WARN", type="TEST", detail="world")
    out = tmp_path / "snap.sqlite"

    result = export_journal.export_journal(tmp_path, out)

    assert Path(result["out"]) == out
    assert result["rows"]["events"] == 2
    assert source.exists(), "导出不得删除或修改原始流水"
    assert export_journal.main(["--state-dir", str(tmp_path), "--out", str(out)]) == 0


def test_export_journal_missing_source(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        export_journal.export_journal(tmp_path, tmp_path / "snap.sqlite")
    assert export_journal.main(["--state-dir", str(tmp_path)]) == 1


# ---------------------------------------------------------------- 进程守护


def _child(code: str, *args: str) -> list[str]:
    return [sys.executable, "-c", code, *args]


def test_supervise_exits_when_stop_flag_present(tmp_path: Path) -> None:
    (tmp_path / "stop.flag").write_text("", encoding="utf-8")
    app_pid = tmp_path / "app.pid"

    code = supervise.run(_child("raise SystemExit(0)"), tmp_path)

    assert code == 0
    assert not app_pid.exists(), "已有 stop.flag 时不得启动子进程"
    assert not (tmp_path / "supervise.pid").exists()


def test_supervise_stops_after_child_writes_stop_flag(tmp_path: Path) -> None:
    counter = tmp_path / "runs.txt"
    flag = tmp_path / "stop.flag"
    code = (
        "import sys, pathlib\n"
        "pathlib.Path(sys.argv[1]).open('a', encoding='utf-8').write('x')\n"
        "pathlib.Path(sys.argv[2]).write_text('', encoding='utf-8')\n"
        "raise SystemExit(0)\n"
    )

    exit_code = supervise.run(
        _child(code, str(counter), str(flag)),
        tmp_path,
        restart_delay=0.01,
        stop_poll=0.02,
    )

    assert exit_code == 0
    assert counter.read_text(encoding="utf-8") == "x", "写入 stop.flag 后不得重新拉起"
    assert (tmp_path / "app.pid").exists()


def test_supervise_restarts_child_until_max_restarts(tmp_path: Path) -> None:
    counter = tmp_path / "runs.txt"
    code = (
        "import sys, pathlib\n"
        "pathlib.Path(sys.argv[1]).open('a', encoding='utf-8').write('x')\n"
        "raise SystemExit(3)\n"
    )

    exit_code = supervise.run(
        _child(code, str(counter)),
        tmp_path,
        restart_delay=0.01,
        stop_poll=0.02,
        max_restarts=1,
    )

    assert exit_code == 3
    assert counter.read_text(encoding="utf-8") == "xx", "首次启动 + 一次重启"
    assert supervise.read_pid(tmp_path / "app.pid") is not None


def test_supervise_cli_requires_command(tmp_path: Path) -> None:
    assert supervise.main(["--state-dir", str(tmp_path)]) == 2


# ---------------------------------------------------------------- 容器与部署文件


def test_dockerfile_matches_design() -> None:
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "FROM python:3.11-slim" in text
    assert "ENV TZ=Asia/Shanghai" in text
    assert "useradd -m -u 1000 trader" in text
    assert "COPY cta ./cta" in text
    assert "COPY backtest ./backtest" in text
    assert "COPY scripts ./scripts" in text
    assert "COPY config ./config" in text
    assert "COPY frozen ./frozen" in text
    assert "USER trader" in text
    assert "python -m cta.app --mode $MODE --frozen $FROZEN" in text


def test_compose_matches_design() -> None:
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")

    assert "container_name: cta-trader" in text
    assert "image: cta-trader:latest" in text
    assert "restart: unless-stopped" in text
    assert "env_file: .env" in text
    assert "mem_limit: 2g" in text
    assert 'test: ["CMD", "python", "scripts/healthcheck.py"]' in text
    assert "interval: 30s" in text
    assert 'max-size: "10m"' in text
    assert 'max-file: "5"' in text
    assert "./config:/app/config:ro" in text
    assert "./state:/app/state" in text
    assert "--mode $$MODE --frozen $$FROZEN" in text


def test_env_example_has_names_without_secret_values() -> None:
    lines = [
        line.strip()
        for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    mapping = dict(line.split("=", 1) for line in lines)

    for name in (
        "MODE",
        "FROZEN",
        "TQ_AUTH_USER",
        "TQ_AUTH_PASSWORD",
        "TQ_BROKER_ID",
        "TQ_ACCOUNT_ID",
        "TQ_ACCOUNT_PASSWORD",
        "ALERT_WEBHOOKS",
        "HEARTBEAT_URL",
    ):
        assert name in mapping, name
    for name in (
        "TQ_AUTH_USER",
        "TQ_AUTH_PASSWORD",
        "TQ_BROKER_ID",
        "TQ_ACCOUNT_ID",
        "TQ_ACCOUNT_PASSWORD",
    ):
        assert mapping[name] == "", f"{name} 在模板中不得写入任何值（规则页 K13）"
