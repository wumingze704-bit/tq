"""写入人工控制命令：暂停、恢复、一键清仓与状态查询。

设计 §6.8 人工控制。命令写入 `state/control.json`，主循环每秒读取；`status` 只读取
`state/state.json` 打印摘要，不连接 TqApi、不下单。

用法：
  python scripts/ctl.py pause    [--state-dir state] [--note "..."]
  python scripts/ctl.py resume   [--state-dir state]
  python scripts/ctl.py flatten  [--state-dir state]
  python scripts/ctl.py status   [--state-dir state]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cta.control import COMMANDS, RESUME, STATUS, ControlFile  # noqa: E402
from cta.state import STATE_FILE, StateCorruptError, StateStore  # noqa: E402


def _status_payload(state: dict) -> dict:
    """从 state.json 提取 ctl status 需要的摘要（不打印凭据）。"""

    guard = state.get("guard") if isinstance(state.get("guard"), dict) else {}
    positions = state.get("positions") if isinstance(state.get("positions"), dict) else {}
    universe = state.get("universe") if isinstance(state.get("universe"), dict) else {}
    pending = state.get("pending_intents") if isinstance(state.get("pending_intents"), list) else []
    return {
        "state": guard.get("state", state.get("state", "UNKNOWN")),
        "positions": sorted(positions),
        "position_count": len(positions),
        "active_products": universe.get("active", []),
        "pending_intents": len(pending),
        "updated": state.get("updated", ""),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="人工控制（设计 §6.8）")
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("--state-dir", default=str(ROOT / "state"))
    parser.add_argument("--note", default="")
    args = parser.parse_args(argv)

    state_dir = Path(args.state_dir)
    store = StateStore(state_dir)
    if args.command == STATUS:
        try:
            state = store.load()
        except StateCorruptError as error:
            print(f"状态不可读：{error}", file=sys.stderr)
            return 1
        if store.last_recovery is not None:
            print(f"警告：已从备份恢复（{store.last_recovery.source}）", file=sys.stderr)
        if not state:
            print(json.dumps({"state": "UNKNOWN", "note": f"{STATE_FILE} 不存在"}, ensure_ascii=False))
            return 0
        print(json.dumps(_status_payload(state), ensure_ascii=False))
        return 0

    control = ControlFile(state_dir / "control.json")
    written = control.write(args.command, note=args.note)
    payload = {"command": written.command, "requested_at": written.requested_at}
    if args.command == RESUME:
        payload["note"] = "live 模式下 LOCKED 的人工复位会被拒绝（设计 §6.8）"
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
