"""健康检查：心跳文件超过 90 秒未更新判定为不健康。

设计 §6.6 云服务器部署方案（守护与运维）：主循环每 30 秒写心跳文件 `state/heartbeat`，
本脚本判定心跳超过 90 秒为不健康；Docker healthcheck 与主机 cron 都调用它。

用法：
    python scripts/healthcheck.py [--state-dir state] [--max-age 90]

退出码：0 健康；1 不健康（心跳缺失、过旧或不可解析）。
本脚本只读 `state/heartbeat` 的文件时间与内容，不连接 TqApi、不写任何文件。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

HEARTBEAT_FILE = "heartbeat"
#: 心跳超过该秒数即判为不健康（设计 §6.6「守护与运维」）。
DEFAULT_MAX_AGE = 90.0


def heartbeat_path(state_dir: str | Path) -> Path:
    """心跳文件路径 `state/heartbeat`。"""

    return Path(state_dir) / HEARTBEAT_FILE


def read_heartbeat(path: str | Path) -> dict:
    """读取心跳内容；文件不存在或不可解析时返回空字典（判定只看文件时间）。"""

    try:
        with open(Path(path), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def heartbeat_age(path: str | Path, *, now: float | None = None) -> float | None:
    """心跳距今秒数；文件不存在返回 `None`。

    心跳 JSON 的 `time`（纳秒）由主循环写入，作为首选口径；缺失或不可解析时退回文件
    `mtime`。时间落在未来（时钟回拨或异常写入）返回负值，由 `check` 判为不健康
    （设计 §6.6「守护与运维」）。
    """

    target = Path(path)
    if not target.exists():
        return None
    current = time.time() if now is None else float(now)
    stamp = read_heartbeat(target).get("time")
    if isinstance(stamp, (int, float)) and stamp > 0:
        return current - float(stamp) / 1e9
    return current - target.stat().st_mtime


def check(state_dir: str | Path, *, max_age: float = DEFAULT_MAX_AGE, now: float | None = None) -> tuple[bool, str]:
    """返回 `(healthy, 说明)`（设计 §6.6「守护与运维」）。"""

    path = heartbeat_path(state_dir)
    age = heartbeat_age(path, now=now)
    if age is None:
        return False, f"心跳文件不存在：{path}"
    if age < 0:
        return False, f"心跳时间在未来：{path}"
    if age > float(max_age):
        return False, f"心跳超过 {float(max_age):.0f} 秒未更新（{age:.1f} 秒）"
    return True, f"心跳 {age:.1f} 秒前更新"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="心跳健康检查（设计 §6.6）")
    parser.add_argument("--state-dir", default=str(ROOT / "state"))
    parser.add_argument("--max-age", type=float, default=DEFAULT_MAX_AGE)
    args = parser.parse_args(argv)

    healthy, message = check(args.state_dir, max_age=args.max_age)
    stream = sys.stdout if healthy else sys.stderr
    print(json.dumps({"healthy": healthy, "detail": message}, ensure_ascii=False), file=stream)
    return 0 if healthy else 1


if __name__ == "__main__":
    raise SystemExit(main())

