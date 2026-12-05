"""轮次预登记用的信号频率与交易池统计（计划 4 第四节第 2 步、设计 §7.3 S8）。

从一次 `--round diag --mode single` 的诊断运行目录读取：

1. 研究期前 24 个月（`ledger.data.research_start` 起）的每月 TRIGGERED 数与月均；
2. Walk-Forward 的样本外月数（`backtest.walkforward.make_folds`，12 折 × 6 个月）；
3. `预期笔数 = 样本外月数 × 月均 TRIGGERED`（整数，供 sanity S8 读取）；
4. 研究期内每日 ACTIVE 品种数的分布（`equity.csv` 的 `active` 列，只数品种、不看盈亏）。

只读取诊断运行的 `funnel.json` 与 `equity.csv`，不读取任何盈亏指标；不联网、不写文件。

用法：`python scripts/round_freq.py runs/diag/<run_dir> [--months 24]`
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402


def _ledger() -> dict:
    path = ROOT / "progress" / "ledger.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _to_day(value: object) -> int:
    text = str(value or "").replace("-", "")[:8]
    return int(text) if text.isdigit() else 0


def _month_keys(start: int, months: int) -> list[str]:
    """`start` 所在月起连续 `months` 个月的 `YYYYMM` 键。"""
    year, month = divmod(int(start) // 100, 100)
    out: list[str] = []
    for offset in range(int(months)):
        total = year * 12 + (month - 1) + offset
        out.append(f"{total // 12:04d}{total % 12 + 1:02d}")
    return out


def _oos_months(ledger: dict, data_end: int) -> tuple[int, list[dict]]:
    from backtest.walkforward import make_folds
    from cta.clock import TradingCalendar

    start = _to_day((ledger.get("data") or {}).get("research_start"))
    days = [day for day in TradingCalendar.load(ROOT / "data" / "calendar.csv").days if start <= day <= data_end]
    folds = make_folds(days)
    ranges = [{"index": f.index, "oos_start": f.oos_start, "oos_end": f.oos_end} for f in folds]
    return len(folds) * 6, ranges


def _active_stats(run_dir: Path, start: int, end: int) -> dict:
    frame = pd.read_csv(run_dir / "equity.csv")
    days = frame[(frame["trading_day"] >= start) & (frame["trading_day"] <= end)]
    counts = days["active"].astype(int)
    if counts.empty:
        return {"days": 0}
    return {
        "days": int(len(counts)),
        "min": int(counts.min()),
        "p25": float(counts.quantile(0.25)),
        "median": float(counts.median()),
        "p75": float(counts.quantile(0.75)),
        "max": int(counts.max()),
        "mean": float(counts.mean()),
        "days_active_zero": int((counts == 0).sum()),
        "share_active_ge15": float((counts >= 15).mean()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="预登记信号频率与 ACTIVE 分布（计划 4 第四节第 2 步）")
    parser.add_argument("run_dir")
    parser.add_argument("--months", type=int, default=24, help="用于月均的信号窗口月数（默认 24）")
    args = parser.parse_args(argv)

    run_dir = Path(args.run_dir)
    if not run_dir.is_absolute():
        run_dir = ROOT / run_dir
    ledger = _ledger()
    data = ledger.get("data") or {}
    research_start = _to_day(data.get("research_start"))
    research_end = _to_day(data.get("research_end"))
    keys = _month_keys(research_start, args.months)
    allowed = set(keys)

    funnel = json.loads((run_dir / "funnel.json").read_text(encoding="utf-8"))
    monthly: dict[str, dict[str, int]] = {}
    for item in funnel:
        key = str(int(item.get("day", 0)))[:6]
        if key not in allowed:
            continue
        name = str(item.get("strategy", ""))
        bucket = monthly.setdefault(name, {month: 0 for month in keys})
        bucket[key] = int(bucket.get(key, 0)) + int((item.get("counts") or {}).get("TRIGGERED", 0))

    oos_months, folds = _oos_months(ledger, research_end)
    strategies = {}
    for name, counts in sorted(monthly.items()):
        total = int(sum(counts.values()))
        average = total / float(len(keys))
        strategies[name] = {
            "window": f"{keys[0]}..{keys[-1]}",
            "triggered_total": total,
            "monthly_avg": round(average, 4),
            "monthly": counts,
            "zero_months": sorted(month for month, value in counts.items() if value == 0),
        }
    expected = {
        name: int(round(oos_months * block["monthly_avg"]))
        for name, block in strategies.items()
    }
    print(
        json.dumps(
            {
                "run_dir": str(run_dir),
                "months_window": len(keys),
                "oos_months": oos_months,
                "folds": folds,
                "strategies": strategies,
                "expected_trades": expected,
                "active": _active_stats(run_dir, research_start, research_end),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
