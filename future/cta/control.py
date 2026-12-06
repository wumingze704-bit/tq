"""控制文件命令：暂停、恢复、一键清仓与状态查询。

设计 §6.8 人工控制。

- `ControlFile`：`state/control.json` 的原子写与读取；字段 `command`、`requested_at`（ns）、`note`。
- `ControlHandler`：主循环每秒读取一次并执行；`pause` 只禁止新开仓、持仓照常管理；
  `resume` 在 `LOCKED` 状态下执行人工复位（仅 `paper`/`shadow`，`live` 拒绝并提示回到影子盘）；
  `flatten` 全部平仓并进入 `LOCKED`；`status` 由 `scripts/ctl.py` 直接读 `state.json` 打印。
- 本模块纯逻辑，不导入 tqsdk；下单动作由调用方注入（`Executor` 在任务 5 第二阶段接入）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from cta.state import atomic_write_json, read_json

CONTROL_FILE = "control.json"

PAUSE = "pause"
RESUME = "resume"
FLATTEN = "flatten"
STATUS = "status"
COMMANDS: tuple[str, ...] = (PAUSE, RESUME, FLATTEN, STATUS)

#: 人工复位只在本地模拟与影子盘开放（设计 §6.8）。
RESUME_RESET_MODES: tuple[str, ...] = ("paper", "shadow")
LOCKED = "LOCKED"


@dataclass(frozen=True)
class Control:
    """一条控制命令（由 `scripts/ctl.py` 写入）。"""

    command: str
    requested_at: int
    note: str = ""


class ControlFile:
    """`state/control.json` 的读写（原子写，主循环每秒读取一次）。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def write(self, command: str, *, note: str = "", at_ns: int | None = None) -> Control:
        if command not in COMMANDS:
            raise ValueError(f"未知控制命令：{command}")
        control = Control(
            command=command,
            requested_at=int(time.time_ns() if at_ns is None else at_ns),
            note=note,
        )
        atomic_write_json(
            self.path,
            {"command": control.command, "requested_at": control.requested_at, "note": control.note},
        )
        return control

    def read(self) -> Control | None:
        """读取命令；文件不存在返回 None，内容非法抛 `ValueError`。"""

        if not self.path.exists():
            return None
        try:
            payload = read_json(self.path)
        except (OSError, ValueError) as error:
            raise ValueError(f"control.json 不可解析：{error}") from error
        if not isinstance(payload, dict):
            raise ValueError("control.json 顶层必须是对象")
        command = payload.get("command")
        if command not in COMMANDS:
            raise ValueError(f"未知控制命令：{command!r}")
        return Control(
            command=str(command),
            requested_at=int(payload.get("requested_at", 0)),
            note=str(payload.get("note", "")),
        )

    def clear(self) -> None:
        """命令执行完后删除，避免下一次循环重复执行（设计 §6.8）。"""

        if self.path.exists():
            self.path.unlink()


class ControlHandler:
    """把控制命令作用到运行状态；动作由调用方注入，便于离线测试（设计 §6.8）。"""

    def __init__(
        self,
        *,
        mode: str,
        guard_state: object,
        pause: object,
        resume: object,
        flatten: object,
    ) -> None:
        self.mode = mode
        self._guard_state = guard_state
        self._pause = pause
        self._resume = resume
        self._flatten = flatten

    def handle(self, control: Control | None) -> str:
        """返回执行结果标签：idle / paused / resumed / flatten / resume_rejected_live_locked / status。"""

        if control is None:
            return "idle"
        if control.command == PAUSE:
            self._pause()
            return "paused"
        if control.command == RESUME:
            state = self._guard_state()
            if state == LOCKED and self.mode not in RESUME_RESET_MODES:
                return "resume_rejected_live_locked"
            self._resume()
            return "resumed"
        if control.command == FLATTEN:
            self._flatten()
            return "flatten"
        return "status"
