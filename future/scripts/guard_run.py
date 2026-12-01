"""带超时运行外部命令：超时先发中断事件，再按子进程 PID 结束进程树并返回 124。

规则页第六节第 2 条防挂起。
"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys

TIMEOUT_EXIT_CODE = 124
GRACE_SECONDS = 10


def kill_tree(pid: int) -> None:
    """按 PID 结束整棵进程树（只作用于本次命令启动的子进程）。"""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        return
    try:
        os.killpg(os.getpgid(pid), 9)
    except OSError:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def run_with_timeout(cmd: list[str], timeout: float) -> int:
    """启动 cmd 并等待；超时返回 124，否则原样返回子进程退出码。"""
    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(cmd, creationflags=creationflags)
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        pass
    if os.name == "nt":
        try:
            proc.send_signal(signal.CTRL_BREAK_EVENT)
        except (OSError, ValueError):
            pass
    try:
        proc.wait(timeout=GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        pass
    if proc.poll() is None:
        kill_tree(proc.pid)
    print(f"TIMEOUT {int(timeout)}")
    return TIMEOUT_EXIT_CODE


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="带超时运行外部命令（超时返回 124）")
    parser.add_argument("--timeout", type=float, required=True, help="超时秒数")
    parser.add_argument("cmd", nargs=argparse.REMAINDER, help="-- 之后的命令")
    args = parser.parse_args(argv)
    cmd = list(args.cmd)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        print("guard_run: 缺少要运行的命令", file=sys.stderr)
        return 2
    return run_with_timeout(cmd, args.timeout)


if __name__ == "__main__":
    raise SystemExit(main())
