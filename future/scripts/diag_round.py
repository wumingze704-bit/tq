"""轮次诊断批处理（任务 4 第 3 步第 2 项）：沿用同一组逐折尺度，不重新选择尺度。

用法：`python scripts/diag_round.py --round R-A --strategies A --from runs/R-A/auto-wf-<时间戳>`

依次运行：压力成本、极端成本、参数平原（可调参数 ±20%，取自 strategies.toml 的 `tunable`）、
固定全池对照（`--no-universe`）。全部为 kind=diagnostic，不计试验。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TUNABLE = {"A": ["N", "k_atr", "delta_atr", "m_vol"], "B": ["theta", "p_atr", "W"], "C": ["q", "L"], "D": ["sigma", "rsi_long", "adx_max"]}


def _run(command: list[str]) -> dict:
    print("RUN", " ".join(command), flush=True)
    proc = subprocess.run(
        [sys.executable, "-m", "backtest.run", *command],
        cwd=str(ROOT), capture_output=True, text=True, timeout=1800, check=False,
    )
    tail = (proc.stdout or "").strip().splitlines()
    print(proc.stdout or "", flush=True)
    if proc.returncode != 0:
        print(proc.stderr[-2000:] if proc.stderr else "", file=sys.stderr, flush=True)
        raise SystemExit(f"诊断运行失败 rc={proc.returncode}: {' '.join(command)}")
    return json.loads(tail[-1]) if tail else {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="轮次诊断批处理（不计试验）")
    parser.add_argument("--round", required=True)
    parser.add_argument("--strategies", required=True)
    parser.add_argument("--from", dest="source", required=True, help="该轮次 wf 运行目录")
    args = parser.parse_args(argv)

    names = [item.strip() for item in str(args.strategies).split(",") if item.strip()]
    common = ["--round", args.round, "--strategies", args.strategies, "--mode", "wf",
              "--fold-scales-from", args.source]
    results: list[dict] = []
    for cost in ("stress", "extreme"):
        results.append(_run([*common, "--scale", "selected", "--cost", cost]))
    for name in names:
        for param in TUNABLE.get(name, []):
            for delta in ("+0.2", "-0.2"):
                results.append(_run([*common, "--scale", "selected", "--cost", "base",
                                     "--perturb", f"{param}={delta}"]))
    results.append(_run([*common, "--scale", "selected", "--cost", "base", "--no-universe"]))
    out = {"round": args.round, "source": args.source, "runs": results}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
