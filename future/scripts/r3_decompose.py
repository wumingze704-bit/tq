"""R3 诊断脚本：逐年 IC 分解 + 多空腿分解（纯诊断，不产生回测运行、不计试验）。

只读：
* `data/bars_all.parquet`（连续序列与特征，不取数）；
* 已有的 `artifacts/backtest/<run>/trades.csv` 与 `equity_daily.csv`（成交腿分解）。

产出写到 `artifacts/diagnosis/r3/`（不是 `artifacts/backtest/`，因此不构成新的试验运行）。

用法::

    cd future
    python scripts/r3_decompose.py
    python scripts/r3_decompose.py --run-dir artifacts/backtest/combined_h10_20180101-20231231_r2backfill
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import research_core as rc                                              # noqa: E402
from cnfut.backtest.diagnosis import (contribution, decompose_trades,   # noqa: E402
                                      last_close_by_symbol, leg_daily_stats,
                                      multipliers_by_symbol, rank_ic_series,
                                      summarize_legs, yearly_stats)
from cnfut.backtest.metrics import newey_west_t                         # noqa: E402
from cnfut.config import RollParams                                     # noqa: E402
from cnfut.data.rolling_contract import build_continuous                # noqa: E402

STRATEGIES = (("combined", "score"), ("carry_only", "carry_roll"))


def build_window(path: Path, start: pd.Timestamp, end: pd.Timestamp):
    """连续序列 + 特征 + 合约乘数；`combined` 的 score 在**全样本**上算完再切窗口。"""
    bars = rc.load_bars(path)
    cont = build_continuous(bars, RollParams())
    features = rc.build_features(cont)
    features = features.merge(
        bars[["symbol", "trade_date", "volume_multiple", "price_tick"]]
        .rename(columns={"symbol": "exec_symbol"}),
        on=["exec_symbol", "trade_date"], how="left")
    features["score"] = rc.combined_score(features, rc.SCORE_WEIGHTS)
    window = features[(features["trade_date"] >= start)
                      & (features["trade_date"] <= end)].copy()
    return bars, window


def leg_pnl_table(legs: dict) -> pd.DataFrame:
    """把 `decompose_trades` 的每腿逐年净额摊成表（year × leg）。"""
    years = sorted({int(year) for leg in legs for year in legs[leg]["net_by_year"]})
    rows = []
    for year in years:
        row = {"year": year}
        for leg in ("long", "short"):
            row[leg] = legs[leg]["net_by_year"].get(year, 0.0)
        row["total"] = round(row["long"] + row["short"], 2)
        rows.append(row)
    return pd.DataFrame(rows)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="R3 逐年 IC 与多空腿分解（纯诊断）")
    parser.add_argument("--data", default="data/bars_all.parquet")
    parser.add_argument("--start", default="2018-01-01")
    parser.add_argument("--end", default="2023-12-31")
    parser.add_argument("--horizon", type=int, default=10)
    parser.add_argument("--capital", type=float, default=20000.0)
    parser.add_argument("--run-dir",
                        default="artifacts/backtest/combined_h10_20180101-20231231_r2backfill")
    parser.add_argument("--out", default="artifacts/diagnosis/r3")
    args = parser.parse_args(argv)

    start, end = pd.Timestamp(args.start), pd.Timestamp(args.end)
    bars, window = build_window(Path(args.data), start, end)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    ic_tables, leg_tables = [], []
    for name, column in STRATEGIES:
        series = rank_ic_series(window, column, args.horizon)
        table = yearly_stats(series, args.horizon)
        table.insert(0, "strategy", name)
        all_row = pd.DataFrame([{
            "strategy": name, "year": "all", "days": int(len(series)),
            "mean": round(float(series.mean()), 4),
            "nw_t": round(newey_west_t(series, args.horizon), 2)}])
        ic_tables.append(pd.concat([table, all_row], ignore_index=True))
        legs = summarize_legs(leg_daily_stats(window, column, args.horizon), args.horizon)
        legs.insert(0, "strategy", name)
        leg_tables.append(legs)

    ic_table = pd.concat(ic_tables, ignore_index=True)
    leg_table = pd.concat(leg_tables, ignore_index=True)
    ic_table.to_csv(out_dir / "ic_yearly.csv", index=False, encoding="utf-8-sig")
    leg_table.to_csv(out_dir / "legs_signal.csv", index=False, encoding="utf-8-sig")

    run_dir = Path(args.run_dir)
    trades = pd.read_csv(run_dir / "trades.csv")
    equity = pd.read_csv(run_dir / "equity_daily.csv", index_col=0, parse_dates=True)
    pnl = decompose_trades(trades, multipliers_by_symbol(bars), last_close_by_symbol(bars),
                           args.capital, float(equity["equity"].iloc[-1]))
    shares = contribution(pnl["legs"])
    pnl_table = leg_pnl_table(pnl["legs"])
    pnl_table.to_csv(out_dir / "legs_pnl_yearly.csv", index=False, encoding="utf-8-sig")
    (out_dir / "legs_pnl.json").write_text(
        json.dumps({"run_dir": str(run_dir), "legs": pnl["legs"],
                    "reconcile": pnl["reconcile"], "skipped": pnl["skipped"],
                    "share": shares, "anomalies": pnl["anomalies"]},
                   ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {"window": [args.start, args.end], "horizon": args.horizon,
               "ic_yearly": ic_table.to_dict(orient="records"),
               "legs_signal": leg_table.to_dict(orient="records"),
               "legs_pnl": {"run_dir": str(run_dir), "reconcile": pnl["reconcile"],
                            "share": shares, "skipped": pnl["skipped"],
                            "by_year": pnl_table.to_dict(orient="records")}}
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"[done] {out_dir}")
    if pnl["reconcile"]["ok"] is False:
        print("[警告] 成交腿分解与引擎最后权益不一致，结果作废（见 reconcile）")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

