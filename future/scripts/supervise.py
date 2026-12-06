"""本机（无 Docker）进程守护：子进程退出后重新拉起，收到停止标志时退出。

设计 §6.6 云服务器部署方案（守护与运维）：本机以
`python scripts/supervise.py -- <PY> -m cta.app --mode paper --frozen frozen/<编号>` 运行；
子进程退出 10 秒后重新拉起；守护进程 PID 写 `state/supervise.pid`，子进程 PID 写 `state/app.pid`；
`state/stop.flag` 存在时不再拉起并正常退出。

只操作本脚本自己启动的子进程（规则页 K14）：不使用批量结束 python 的命令。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

APP_PID_FILE = "app.pid"
SUPERVISE_PID_FILE = "supervise.pid"
STOP_FLAG = "stop.flag"
#: 子进程退出后重新拉起前的等待秒数（设计 §6.6）。
RESTART_DELAY = 10.0
#: 等待子进程/停止标志的轮询间隔（秒）。
STOP_POLL = 1.0


def stop_requested(state_dir: str | Path) -> bool:
    """`state/stop.flag` 是否存在（设计 §6.6「守护与运维」）。"""

    return (Path(state_dir) / STOP_FLAG).exists()


def _write_pid(path: Path, pid: int) -> None:
    """原子写入 PID 文件（先写 `.tmp` 再替换）。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(f"{int(pid)}\n", encoding="utf-8")
    os.replace(tmp, path)


def read_pid(path: str | Path) -> int | None:
    """读取 PID 文件；不存在或不可解析返回 `None`。"""

    try:
        text = Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _terminate(process: subprocess.Popen) -> None:
    """结束本脚本启动的子进程（先 terminate，10 秒后仍未退出才 kill）。"""

    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def _sleep(delay: float, poll: float, state_dir: Path) -> bool:
    """分段睡眠，期间出现 stop.flag 立即返回 `False`（不 sleep 等待停止信号）。"""

    end = time.time() + float(delay)
    while time.time() < end:
        if stop_requested(state_dir):
            return False
        time.sleep(max(0.0, min(poll, end - time.time())))
    return not stop_requested(state_dir)


def run(
    cmd: list[str],
    state_dir: str | Path,
    *,
    restart_delay: float = RESTART_DELAY,
    stop_poll: float = STOP_POLL,
    max_restarts: int | None = None,
    echo=print,
) -> int:
    """守护循环：启动子进程、写 PID、退出后重启，`stop.flag` 出现时退出。

    `max_restarts` 仅用于测试与人工限制（None 表示不限制）。返回值：正常停止为 0，
    否则为最后一次子进程退出码（设计 §6.6）。
    """

    state = Path(state_dir)
    state.mkdir(parents=True, exist_ok=True)
    _write_pid(state / SUPERVISE_PID_FILE, os.getpid())
    restarts = 0
    last_code = 0
    stopped = False
    try:
        while True:
            if stop_requested(state):
                echo("检测到 stop.flag：守护退出")
                stopped = True
                break
            echo("启动子进程：" + " ".join(cmd))
            process = subprocess.Popen(cmd, cwd=str(ROOT))
            _write_pid(state / APP_PID_FILE, int(process.pid))
            child_stopped = False
            while True:
                try:
                    last_code = int(process.wait(timeout=stop_poll))
                    break
                except subprocess.TimeoutExpired:
                    if stop_requested(state):
                        echo("检测到 stop.flag：结束子进程")
                        _terminate(process)
                        child_stopped = True
                        break
            if child_stopped:
                stopped = True
                break
            echo(f"子进程退出，退出码 {last_code}")
            if stop_requested(state):
                stopped = True
                break
            if max_restarts is not None and restarts >= int(max_restarts):
                echo("达到最大重启次数：守护退出")
                break
            if not _sleep(restart_delay, stop_poll, state):
                stopped = True
                break
            restarts += 1
    finally:
        pid_path = state / SUPERVISE_PID_FILE
        if pid_path.exists() and read_pid(pid_path) == os.getpid():
            try:
                pid_path.unlink()
            except OSError:
                pass
    if stopped:
        return 0
    return last_code


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--" in argv:
        index = argv.index("--")
        head, command = argv[:index], argv[index + 1 :]
    else:
        head, command = argv, []

    parser = argparse.ArgumentParser(description="本机进程守护（设计 §6.6）")
    parser.add_argument("--state-dir", default=str(ROOT / "state"))
    parser.add_argument("--restart-delay", type=float, default=RESTART_DELAY)
    parser.add_argument("--max-restarts", type=int, default=None)
    args = parser.parse_args(head)

    if not command:
        print("用法：python scripts/supervise.py [--state-dir state] -- <命令...>", file=sys.stderr)
        return 2
    return run(
        command,
        args.state_dir,
        restart_delay=args.restart_delay,
        max_restarts=args.max_restarts,
    )


if __name__ == "__main__":
    raise SystemExit(main())

