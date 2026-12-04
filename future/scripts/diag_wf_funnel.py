"""Walk-Forward 运行诊断：读取最近一次 `runs/diag/*` 的 sanity.json、meta.json 与 folds/oos.json，
输出每折首笔 TRIGGERED 距折起点的交易日数与每月 TRIGGERED 数（设计 §7.3 S2/S3；规则页 Q7）。

用法（`future/` 下）：`.venv/Scripts/python.exe scripts/diag_wf_funnel.py`。
只读运行产物，不写文件、不联网。
"""

from __future__ import annotations

import glob
import json
import os

from cta.clock import TradingCalendar
from cta.data.store import KlineStore


def main() -> int:
    runs = sorted(glob.glob("runs/diag/*-diagnostic-*"), key=os.path.getmtime)
    if not runs:
        print("没有 runs/diag 诊断运行")
        return 1
    run_dir = runs[-1]
    print("run_dir", run_dir)
    meta = json.load(open(os.path.join(run_dir, "meta.json"), encoding="utf-8"))
    sanity = json.load(open(os.path.join(run_dir, "sanity.json"), encoding="utf-8"))
    oos = json.load(open(os.path.join(run_dir, "folds", "oos.json"), encoding="utf-8"))
    stats = oos.get("stats") or {}
    folds = meta.get("folds") or []
    calendar = sorted(int(day) for day in TradingCalendar.load(KlineStore("data").calendar_path).days)
    index = {day: position for position, day in enumerate(calendar)}
    funnel = stats.get("funnel") or []
    print("sanity", sanity["verdict"])
    for code, item in sanity["items"].items():
        print(" ", code, item["status"], item["detail"][:80])
    print("trades", len(oos.get("trades") or []))
    print("shadow", stats.get("shadow_summary"))
    print("flatten_events", stats.get("flatten_events"))
    print("scale_usage", stats.get("scale_usage"))
    print("reject_reasons", dict(sorted((stats.get("reject_reasons") or {}).items())[:8]))
    for fold in folds:
        begin, end = int(fold["start"]), int(fold["end"])
        triggered = [
            item
            for item in funnel
            if begin <= int(item["day"]) <= end and int((item["counts"] or {}).get("TRIGGERED", 0)) > 0
        ]
        days = sorted({int(item["day"]) for item in triggered})
        first = None if not days else index[days[0]] - index[begin]
        months: dict[str, int] = {}
        for item in triggered:
            day = int(item["day"])
            key = f"{day // 10000}-{(day // 100) % 100:02d}"
            months[key] = months.get(key, 0) + int(item["counts"]["TRIGGERED"])
        print(
            "fold", fold["index"], begin, end, "first_trigger_days", first,
            "monthly", dict(sorted(months.items())),
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
