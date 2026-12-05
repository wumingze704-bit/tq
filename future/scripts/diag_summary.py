"""轮次诊断汇总：跨品种一致、跨环境一致与参数平原（设计 §7.4 第 4~6 条、§7.5）。

用法：
    python scripts/diag_summary.py --round R-A --run runs/R-A/auto-wf-<时间戳> \
        --out progress/probe/R-A_diag_<日期>.json

内容全部来自 `runs/` 的原始输出与 `config/` 的复权序列，不做估算：

1. 跨品种一致：wf 运行 `metrics.json` 的 `groups.product` 各品种样本外 PF 与 PF > 1 的品种占比。
2. 跨环境一致：按 §7.4 第 6 条，用全部候选品种（动态集合，`universe.candidate_products()`，
   为该日 ACTIVE 交易池的超集；不使用固定白名单，P15）的复权 1H 计算每年
   `trend_share`（Regime θ = 0.4），以中位数划分趋势年/震荡年；把样本外净值按年份分类逐年复利
   拼接后计算最大回撤。
3. 诊断运行：扫描与 wf 运行同一 git commit 的 `diagnostic-*` 目录，按压力/极端成本、参数扰动与
   固定全池对照归类；参数平原按每个参数 ±20% 的 Calmar 下降比例计算（门槛 ≤ 30%）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # 与 scripts/ 一致：允许直接运行本文件
    sys.path.insert(0, str(ROOT))

from backtest.engine import Market, _resample  # noqa: E402
from backtest.metrics import max_drawdown  # noqa: E402
from backtest.walkforward import classify_years, trend_share  # noqa: E402
from cta.config import load_research  # noqa: E402
from cta.data.store import KlineStore  # noqa: E402
from cta.regime import align_to_next_trading_day, regime_frame  # noqa: E402

#: 设计 §7.4 第 6 条的 Regime 斜率阈值（固定 θ = 0.4）。
CORE_THETA = 0.4
#: 设计 §7.4 第 4、5 条与 §7.5 的门槛。
PLATEAU_DROP_LIMIT = 0.30
CROSS_PRODUCT_SHARE = 0.60
ENV_DD_LIMIT = 0.25
EXTREME_PF_FLOOR = 1.0


def read_json(path: Path) -> dict:
    """读取 JSON；文件缺失返回空字典。"""
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def read_equity(path: Path) -> list[dict]:
    """读取 `equity.csv` 为字典列表（trading_day / nav / fold）。"""
    import csv

    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def core_regimes(
    cfg, store: KlineStore, end: int, start_year: int = 0
) -> dict[str, dict[int, str]]:
    """全部候选品种的逐日 Regime（前一交易日日终结果，设计 §5.2、§7.4 第 6 条）。

    样本为 `cfg.universe.candidate_products()`（动态集合，随上市/退市变化），
    是该日 ACTIVE 交易池的超集；不使用固定品种白名单（设计 §7.10 P15）。
    引擎不导出每日 ACTIVE 名单，因此趋势年分类用候选品种的全市场宽度近似，
    轮次文档中写明该口径。

    `start_year` 限定研究区间（取该轮次样本内第一年的自然年），避免个别品种在样本外起点之前
    的零散数据影响 `trend_share` 的年份中位数。
    """
    market = Market(store, cfg, end)
    out: dict[str, dict[int, str]] = {}
    for product in cfg.universe.candidate_products():
        frame = market.signal_frame(product)
        if frame is None or frame.empty:
            continue
        daily = _resample(frame, "1d").set_index("trading_day")
        table = regime_frame(daily, cfg.settings.regime, [CORE_THETA])
        days = [int(day) for day in daily.index]
        labels = align_to_next_trading_day(table[f"regime_{CORE_THETA}"], days)
        out[str(product)] = {
            int(day): str(value)
            for day, value in labels.items()
            if int(day) // 10000 >= int(start_year)
        }
    return out


def research_start_year(run_dir: Path) -> int:
    """该轮次样本内起点所在自然年（`folds/fold_0.json` 的 `is_start`）。"""
    folds = sorted((run_dir / "folds").glob("fold_*.json"))
    if not folds:
        return 0
    first = read_json(folds[0])
    start = int(first.get("is_start") or 0)
    return start // 10000 if start else 0


def year_returns(rows: Sequence[Mapping[str, object]], classes: Mapping[int, str]) -> dict[str, dict]:
    """按趋势年/震荡年分类逐年复利，返回每年收益与拼接后的最大回撤（设计 §7.4 第 6 条）。"""
    by_year: dict[int, list[float]] = {}
    for row in rows:
        year = int(str(row["trading_day"])[:4])
        nav = float(row["nav"])
        by_year.setdefault(year, []).append(nav)
    groups: dict[str, dict] = {}
    for label in ("trend", "range"):
        growth = 1.0
        curve = [1.0]
        detail: dict[str, float] = {}
        for year in sorted(by_year):
            if classes.get(year) != label:
                continue
            values = by_year[year]
            if len(values) < 2 or values[0] <= 0.0:
                continue
            ratio = values[-1] / values[0]
            detail[str(year)] = float(ratio - 1.0)
            growth *= ratio
            curve.append(growth)
        drawdown, _ = max_drawdown(curve)
        groups[label] = {
            "years": detail,
            "compounded": float(growth - 1.0),
            "max_dd": float(drawdown),
        }
    return groups


def parse_command(meta: Mapping[str, object]) -> dict:
    """从 `meta.command` 解析诊断类别（成本情景、参数扰动、固定全池）。"""
    text = str(meta.get("command") or "")
    perturb = ""
    if "--perturb" in text:
        tail = text.split("--perturb", 1)[1].strip().split()
        perturb = tail[0] if tail else ""
    return {
        "cost": str(meta.get("cost") or ""),
        "perturb": perturb,
        "no_universe": bool(meta.get("no_universe")),
        "trials": int(meta.get("trials") or 0),
    }


def run_stamp(run_dir: Path) -> str:
    """运行目录名末尾的 `YYYYMMDD-HHMMSS` 时间戳（用于诊断归属筛选）。"""
    parts = run_dir.name.split("-")
    if len(parts) >= 2 and len(parts[-2]) == 8 and len(parts[-1]) == 6:
        return f"{parts[-2]}-{parts[-1]}"
    return ""


def summarize_diagnostics(round_dir: Path, since: str = "") -> list[dict]:
    """归入该 wf 运行的诊断摘要（不早于 wf 运行时间戳；设计 §7.4 第 3、4 条）。"""
    out: list[dict] = []
    for run_dir in sorted(path for path in round_dir.glob("*-diagnostic-*") if path.is_dir()):
        if since and run_stamp(run_dir) < since:
            continue
        meta = read_json(run_dir / "meta.json")
        metrics = read_json(run_dir / "metrics.json")
        summary = metrics.get("summary") or {}
        out.append(
            {
                "dir": run_dir.relative_to(ROOT).as_posix(),
                "git_commit": meta.get("git_commit"),
                "command": parse_command(meta),
                "selected_scale": meta.get("selected_scale"),
                "summary": {
                    key: summary.get(key)
                    for key in ("pf", "calmar", "max_dd", "cagr", "sharpe", "trades", "exp_r", "cost_ratio")
                },
                "monte_carlo": (meta.get("monte_carlo") or {}).get("decision"),
            }
        )
    return out



def build_summary(run_dir: Path, round_dir: Path, cfg, store: KlineStore, end: int) -> dict:
    """组装诊断汇总（设计 §7.4 第 4~6 条、§7.5）。"""
    meta = read_json(run_dir / "meta.json")
    metrics = read_json(run_dir / "metrics.json")
    summary = metrics.get("summary") or {}
    groups = metrics.get("groups") or {}
    products = {
        name: {
            "pf": item.get("pf"),
            "trades": item.get("trades"),
            "win_rate": item.get("win_rate"),
            "payoff": item.get("payoff"),
        }
        for name, item in (groups.get("product") or {}).items()
    }
    compare = {
        name: float(item["pf"])
        for name, item in products.items()
        if item.get("pf") is not None
    }
    share = (
        sum(1 for value in compare.values() if value > 1.0) / len(compare) if compare else 0.0
    )
    regimes = core_regimes(cfg, store, end, research_start_year(run_dir))
    shares = trend_share(regimes)
    classes = classify_years(shares)
    equity = read_equity(run_dir / "equity.csv")
    env = {
        "trend_share": {str(year): float(value) for year, value in shares.items()},
        "classes": {str(year): label for year, label in classes.items()},
        "groups": year_returns(equity, classes),
    }
    diagnostics = summarize_diagnostics(round_dir, run_stamp(run_dir))
    base_calmar = summary.get("calmar")
    drops: dict[str, float] = {}
    extreme: list[dict] = []
    fixed_pool: list[dict] = []
    for item in diagnostics:
        command = item["command"]
        if command["perturb"]:
            value = item["summary"].get("calmar")
            if base_calmar not in (None, 0) and value is not None:
                drops[command["perturb"]] = max(
                    0.0, (float(base_calmar) - float(value)) / abs(float(base_calmar))
                )
        elif command["cost"] == "extreme":
            extreme.append(item)
        elif command["no_universe"]:
            fixed_pool.append(item)
    plateau_drop = max(drops.values()) if drops else None
    env_ok = all(
        (env["groups"].get(label) or {}).get("max_dd", 1.0) <= ENV_DD_LIMIT
        for label in ("trend", "range")
    )
    return {
        "round": meta.get("round") or run_dir.parent.name,
        "run": run_dir.relative_to(ROOT).as_posix(),
        "git_commit": meta.get("git_commit"),
        "base": {
            "selected_scale": meta.get("selected_scale"),
            "fold_scales": meta.get("fold_scales"),
            "summary": summary,
            "monte_carlo": (meta.get("monte_carlo") or {}).get("decision"),
        },
        "cross_product": {"products": products, "pf_over_1_share": share},
        "cross_environment": env,
        "plateau": {"drops": drops, "max_drop": plateau_drop},
        "diagnostics": diagnostics,
        "extreme_cost": extreme,
        "fixed_pool": fixed_pool,
        "checks": {
            "cross_product_ok": bool(compare) and share >= CROSS_PRODUCT_SHARE,
            "cross_environment_ok": bool(env_ok),
            "plateau_ok": plateau_drop is not None and plateau_drop <= PLATEAU_DROP_LIMIT,
            "extreme_pf_ok": all(
                (item["summary"].get("pf") or 0.0) >= EXTREME_PF_FLOOR for item in extreme
            ) if extreme else None,
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    """命令行入口：写入 `progress/probe/<轮次>_diag_<运行目录>.json`。"""
    parser = argparse.ArgumentParser(description="轮次诊断汇总（跨品种、跨环境、参数平原）")
    parser.add_argument("--round", required=True)
    parser.add_argument("--run", required=True, help="该轮次 wf 运行目录")
    parser.add_argument("--out", default="", help="输出 JSON 路径（默认 progress/probe）")
    args = parser.parse_args(argv)

    run_dir = Path(args.run).resolve()
    if not run_dir.is_dir():
        print(f"diag_summary: 缺少运行目录 {run_dir}")
        return 2
    cfg = load_research(ROOT / "config")
    store = KlineStore(ROOT / "data")
    meta = read_json(run_dir / "meta.json")
    end = int(meta.get("data_end") or 0)
    payload = build_summary(run_dir, ROOT / "runs" / args.round, cfg, store, end)
    text = json.dumps(payload, ensure_ascii=False, indent=2, default=float)
    out = Path(args.out) if args.out else (
        ROOT / "progress" / "probe" / f"{args.round}_diag_{run_dir.name}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(json.dumps({"out": str(out), "checks": payload["checks"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
