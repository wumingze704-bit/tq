"""control.py 与 scripts/ctl.py 的离线测试：控制文件读写、命令语义、状态摘要（设计 §6.8）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cta.control import (
    FLATTEN,
    LOCKED,
    PAUSE,
    RESUME,
    STATUS,
    Control,
    ControlFile,
    ControlHandler,
)
from cta.state import StateStore


def test_control_file_roundtrip_and_clear(tmp_path: Path) -> None:
    control = ControlFile(tmp_path / "control.json")
    assert control.read() is None
    written = control.write(PAUSE, note="收盘前暂停", at_ns=123)
    assert written.command == PAUSE
    assert written.requested_at == 123
    payload = json.loads((tmp_path / "control.json").read_text(encoding="utf-8"))
    assert payload["command"] == PAUSE
    assert payload["note"] == "收盘前暂停"
    read_back = control.read()
    assert read_back == Control(command=PAUSE, requested_at=123, note="收盘前暂停")
    control.clear()
    assert control.read() is None
    assert not (tmp_path / "control.json").exists()


def test_control_file_rejects_unknown_command(tmp_path: Path) -> None:
    control = ControlFile(tmp_path / "control.json")
    with pytest.raises(ValueError):
        control.write("explode")
    (tmp_path / "control.json").write_text('{"command": "explode", "requested_at": 1}', encoding="utf-8")
    with pytest.raises(ValueError):
        control.read()


def test_control_file_rejects_unparsable(tmp_path: Path) -> None:
    path = tmp_path / "control.json"
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError):
        ControlFile(path).read()
    path.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ValueError):
        ControlFile(path).read()


class Recorder:
    def __init__(self, state: str = "NORMAL") -> None:
        self.state = state
        self.calls: list[str] = []

    def guard_state(self) -> str:
        return self.state

    def pause(self) -> None:
        self.calls.append("pause")

    def resume(self) -> None:
        self.calls.append("resume")

    def flatten(self) -> None:
        self.calls.append("flatten")


def make_handler(recorder: Recorder, mode: str = "paper") -> ControlHandler:
    return ControlHandler(
        mode=mode,
        guard_state=recorder.guard_state,
        pause=recorder.pause,
        resume=recorder.resume,
        flatten=recorder.flatten,
    )


def test_handler_pause_and_flatten() -> None:
    recorder = Recorder()
    handler = make_handler(recorder)
    assert handler.handle(None) == "idle"
    assert handler.handle(Control(PAUSE, 1)) == "paused"
    assert handler.handle(Control(FLATTEN, 2)) == "flatten"
    assert handler.handle(Control(STATUS, 3)) == "status"
    assert recorder.calls == ["pause", "flatten"]


def test_handler_resume_in_locked_paper_and_shadow() -> None:
    for mode in ("paper", "shadow"):
        recorder = Recorder(state=LOCKED)
        handler = make_handler(recorder, mode=mode)
        assert handler.handle(Control(RESUME, 1)) == "resumed"
        assert recorder.calls == ["resume"]


def test_handler_resume_rejected_when_live_locked() -> None:
    recorder = Recorder(state=LOCKED)
    handler = make_handler(recorder, mode="live")
    assert handler.handle(Control(RESUME, 1)) == "resume_rejected_live_locked"
    assert recorder.calls == []


def test_handler_resume_allowed_in_live_when_not_locked() -> None:
    recorder = Recorder(state="HALT_NEW")
    handler = make_handler(recorder, mode="live")
    assert handler.handle(Control(RESUME, 1)) == "resumed"
    assert recorder.calls == ["resume"]

# -- scripts/ctl.py -------------------------------------------------------
def test_ctl_pause_and_flatten_write_control_file(tmp_path: Path, capsys) -> None:
    from scripts import ctl

    assert ctl.main(["pause", "--state-dir", str(tmp_path), "--note", "手动"]) == 0
    payload = json.loads((tmp_path / "control.json").read_text(encoding="utf-8"))
    assert payload["command"] == "pause"
    assert payload["note"] == "手动"
    out = json.loads(capsys.readouterr().out.strip())
    assert out["command"] == "pause"

    assert ctl.main(["flatten", "--state-dir", str(tmp_path)]) == 0
    payload = json.loads((tmp_path / "control.json").read_text(encoding="utf-8"))
    assert payload["command"] == "flatten"


def test_ctl_resume_reports_live_restriction(tmp_path: Path, capsys) -> None:
    from scripts import ctl

    assert ctl.main(["resume", "--state-dir", str(tmp_path)]) == 0
    out = json.loads(capsys.readouterr().out.strip())
    assert out["command"] == "resume"
    assert "live" in out["note"]


def test_ctl_status_prints_state_summary(tmp_path: Path, capsys) -> None:
    from scripts import ctl

    StateStore(tmp_path).save(
        {
            "guard": {"state": "NORMAL"},
            "positions": {"FG": {"direction": 1}, "rb": {"direction": -1}},
            "universe": {"active": ["FG", "rb"]},
            "pending_intents": [{"intent_id": "x"}],
            "updated": "2026-12-06T15:15:00+08:00",
        }
    )
    assert ctl.main(["status", "--state-dir", str(tmp_path)]) == 0
    out = json.loads(capsys.readouterr().out.strip())
    assert out["state"] == "NORMAL"
    assert out["positions"] == ["FG", "rb"]
    assert out["position_count"] == 2
    assert out["pending_intents"] == 1
    assert out["updated"].startswith("2026-12-06")


def test_ctl_status_without_state(tmp_path: Path, capsys) -> None:
    from scripts import ctl

    assert ctl.main(["status", "--state-dir", str(tmp_path)]) == 0
    out = json.loads(capsys.readouterr().out.strip())
    assert out["state"] == "UNKNOWN"


def test_ctl_status_corrupt_state_returns_error(tmp_path: Path, capsys) -> None:
    from scripts import ctl

    (tmp_path / "state.json").write_text("{broken", encoding="utf-8")
    assert ctl.main(["status", "--state-dir", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert "不可读" in captured.err

