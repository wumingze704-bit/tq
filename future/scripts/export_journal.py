"""运行中导出 journal 流水的一致性快照。

设计 §6.3 本地状态持久化与恢复：`state/journal.sqlite` 在运行中持续追加，直接复制文件可能
得到撕裂的快照；本脚本用 sqlite3 在线备份 API（`Connection.backup`）生成一致性副本，输出到
`state/` 下的新文件，不修改、不删除原始流水。

用法：
    python scripts/export_journal.py [--state-dir state] [--out state/journal-export-<时间戳>.sqlite]

退出码：0 成功；1 源流水不存在或导出失败。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cta.state import JOURNAL_FILE, TABLES  # noqa: E402


def default_out_path(state_dir: str | Path, *, now: float | None = None) -> Path:
    """默认输出路径：`state/journal-export-YYYYmmdd-HHMMSS.sqlite`。"""

    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() if now is None else now))
    return Path(state_dir) / f"journal-export-{stamp}.sqlite"


def export_journal(
    state_dir: str | Path,
    out_path: str | Path | None = None,
    *,
    tables: tuple[str, ...] = TABLES,
) -> dict:
    """把 `state/journal.sqlite` 在线备份到 `out_path`，返回路径与各表行数（设计 §6.3）。

    源库以只读方式打开，避免误写；备份完成后统计各表行数供运维核对。
    """

    source = Path(state_dir) / JOURNAL_FILE
    if not source.exists():
        raise FileNotFoundError(f"流水库不存在：{source}")
    target = Path(out_path) if out_path is not None else default_out_path(state_dir)
    target.parent.mkdir(parents=True, exist_ok=True)

    src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True, timeout=30.0)
    try:
        dst = sqlite3.connect(str(target), timeout=30.0)
        try:
            src.backup(dst)
            dst.commit()
            counts: dict[str, int] = {}
            for table in tables:
                try:
                    counts[table] = int(dst.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                except sqlite3.Error:
                    counts[table] = 0
        finally:
            dst.close()
    finally:
        src.close()
    return {"source": str(source), "out": str(target), "rows": counts}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出 journal 一致性快照（设计 §6.3）")
    parser.add_argument("--state-dir", default=str(ROOT / "state"))
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)

    try:
        result = export_journal(args.state_dir, args.out or None)
    except (FileNotFoundError, OSError, sqlite3.Error) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

