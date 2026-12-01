"""后台作业启动与状态查询：作业清单、日志路径、超时标记。

规则页第七节后台作业：start 立即返回，_run 子进程执行命令并回写状态。
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JOBS_DIR = ROOT / "state" / "jobs"
LOGS_DIR = ROOT / "logs" / "jobs"
TIMEOUT_EXIT_CODE = 124


def _job_path(name: str) -> Path:
    return JOBS_DIR / f"{name}.json"


def _now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _pid_alive(pid: int) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == 259
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
    except OSError:
        return False
    return True


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def start(name: str, timeout: int, cmd: list[str]) -> int:
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOGS_DIR / f"{name}.log"
    data = {
        "name": name,
        "pid": 0,
        "cmd": cmd,
        "start": _now(),
        "timeout": timeout,
        "status": "running",
        "exit_code": None,
        "log": str(log_path.relative_to(ROOT)).replace("\\", "/"),
        "outputs": [],
    }
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "DETACHED_PROCESS", 0)
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "_run", "--name", name],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=flags, close_fds=True,
    )
    data["pid"] = proc.pid
    _write(_job_path(name), data)
    print(f"started {name} pid={proc.pid} log={data['log']}")
    return 0


def _run(name: str) -> int:
    path = _job_path(name)
    data = _read(path)
    cmd = data["cmd"]
    timeout = data["timeout"]
    log_path = ROOT / data["log"]
    log_path.parent.mkdir(parents=True, exist_ok=True)
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with open(log_path, "a", encoding="utf-8") as log:
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, creationflags=flags)
        try:
            code = proc.wait(timeout=timeout)
            data["status"] = "done" if code == 0 else "failed"
            data["exit_code"] = code
        except subprocess.TimeoutExpired:
            from guard_run import kill_tree

            kill_tree(proc.pid)
            data["status"] = "timeout"
            data["exit_code"] = TIMEOUT_EXIT_CODE
    data["end"] = _now()
    _write(path, data)
    return 0


def status(name: str | None) -> int:
    if name:
        names = [name]
    else:
        names = sorted(p.stem for p in JOBS_DIR.glob("*.json")) if JOBS_DIR.exists() else []
    if not names:
        print("no jobs")
        return 0
    for item in names:
        path = _job_path(item)
        if not path.exists():
            print(f"{item}: not found")
            continue
        data = _read(path)
        if data.get("status") == "running" and not _pid_alive(data.get("pid", 0)):
            data["status"] = "failed"
            data["end"] = _now()
            _write(path, data)
        print(json.dumps({k: data.get(k) for k in
                          ("name", "status", "pid", "exit_code", "start", "timeout", "log")},
                         ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print("usage: job.py start <name> --timeout <秒> -- <命令...> | status [<name>]",
              file=sys.stderr)
        return 2
    action = argv[0]
    if action == "start":
        rest = argv[1:]
        if not rest:
            print("job: 缺少作业名", file=sys.stderr)
            return 2
        name = rest[0]
        timeout = None
        cmd: list[str] = []
        index = 1
        while index < len(rest):
            if rest[index] == "--timeout" and index + 1 < len(rest):
                timeout = int(rest[index + 1])
                index += 2
                continue
            if rest[index] == "--":
                cmd = rest[index + 1:]
                break
            index += 1
        if timeout is None or not cmd:
            print("usage: job.py start <name> --timeout <秒> -- <命令...>", file=sys.stderr)
            return 2
        return start(name, timeout, cmd)
    if action == "status":
        return status(argv[1] if len(argv) > 1 else None)
    if action == "_run":
        rest = argv[1:]
        if "--name" in rest:
            name = rest[rest.index("--name") + 1]
        elif rest:
            name = rest[0]
        else:
            print("job: _run 缺少作业名", file=sys.stderr)
            return 2
        return _run(name)
    print(f"job: 未知命令 {action}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
