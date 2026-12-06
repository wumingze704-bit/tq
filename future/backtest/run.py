"""回测命令行入口（设计 §7.4 第 8 条、§7.5；规则页 K11）。

`python -m backtest.run --round <轮次|diag> --strategies A[,B] --scale <auto|conservative|normal|aggressive|selected>
 --mode wf|single|holdout --cost base|stress|extreme [--fold-scales-from <run 目录>] [--perturb 参数=±0.2]
 [--frozen frozen/<编号>] [--final] [--no-universe] [--strategy-module tests.fixtures.dummy_strategy] [--seed N]`

产物写入 `runs/<轮次>/<尺度>-<kind>-<时间戳>/`：`config_snapshot/`、`metrics.json`、`trades.csv`、`equity.csv`、
`meta.json`。留出集保护：不带 `--final` 或 R-H 未预登记时绝不读取留出集。
"""

from __future__ import annotations

import argparse
import copy
import importlib
import json
import math
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # 允许 `python -m backtest.run` 与直接运行
    sys.path.insert(0, str(ROOT))

from backtest.costs import CostModel  # noqa: E402
from backtest.engine import run_backtest  # noqa: E402
from backtest.metrics import build_metrics  # noqa: E402
from backtest.montecarlo import evaluate as monte_carlo  # noqa: E402
from backtest.montecarlo import r_series  # noqa: E402
from backtest.walkforward import (  # noqa: E402
    SCALES,
    execute_walkforward,
    make_folds,
    perturb_direction,
    perturb_value,
)
from cta.config import build_from_raw, load_research, load_runtime, read_config_dir  # noqa: E402
from cta.data.store import KlineStore  # noqa: E402
from cta.strategies.base import Strategy  # noqa: E402

#: `runs/<轮次>/<尺度>-<kind>-<时间戳>/` 中的 kind（设计 §7.4 第 8 条、§7.5）。
KIND_WF = "wf"
KIND_HOLDOUT = "holdout"
KIND_DIAGNOSTIC = "diagnostic"

#: 策略名 → 模块（真实策略在任务 4 实现；测试用 `--strategy-module`）。
STRATEGY_MODULES: Mapping[str, str] = {
    "A": "cta.strategies.a_breakout",
    "B": "cta.strategies.b_pullback",
    "C": "cta.strategies.c_squeeze",
    "D": "cta.strategies.d_meanrev",
    "E": "cta.strategies.e_xsmom",
    "G": "cta.strategies.g_ma_ladder",
    "I": "cta.strategies.i_carry",
    "K": "cta.strategies.k_keltner_fade",
}


def unique_run_dir(path: Path) -> Path:
    """运行目录去重（设计 §7.4 第 8 条：同一时间戳不得复用）。

    目录已存在时依次追加 `-2`、`-3`……。仅做**命名**选择；真正创建目录时必须用
    `allocate_run_dir`（原子 `mkdir`），否则多个进程在同秒启动会得到同一个名字并互相覆盖（D-54）。
    """
    candidate = Path(path)
    if not candidate.exists():
        return candidate
    index = 2
    while True:
        alternative = candidate.with_name(f"{candidate.name}-{index}")
        if not alternative.exists():
            return alternative
        index += 1


def allocate_run_dir(path: Path) -> Path:
    """原子地创建本次运行的独占目录（设计 §7.4 第 8 条、§7.10 P33）。

    以 `mkdir(exist_ok=False)` 抢占目录名：并发进程即使在同一秒算出同一个候选名，也只有一个能创建成功，
    其余自动改用 `-2`、`-3`……；目录在运行开始时即存在，避免"选名后、写结果前"被另一个进程占用（D-54）。
    """
    base = Path(path)
    candidate = base
    index = 2
    while True:
        try:
            candidate.mkdir(parents=True, exist_ok=False)
            return candidate
        except FileExistsError:
            candidate = base.with_name(f"{base.name}-{index}")
            index += 1


def first_data_day(equity_daily: Sequence[Mapping[str, object]], all_days: Sequence[int]) -> int:
    """单次运行的首个有行情交易日（诊断与留出集的「折起点」不得早于数据起点）。

    单次运行（`--mode single` / `holdout`）没有 Walk-Forward 折，原先把日历首日当作折起点，
    会把数据开始之前的年份算进「首笔信号距折起点」；这里取实际产生净值的首日，缺失时退回日历首日。
    """
    days = [int(row.get("trading_day", 0) or 0) for row in equity_daily]
    days = [day for day in days if day > 0]
    if days:
        return int(min(days))
    return int(min(all_days)) if len(all_days) else 0


def classify_kind(
    *,
    mode: str,
    cost: str,
    round_id: str,
    fold_scales_from: str | None = None,
    perturb: str | None = None,
    no_universe: bool = False,
) -> tuple[str, int]:
    """kind 与 `meta.trials` 映射（设计 §7.4 第 8 条、任务 3 二.8）。"""
    if mode == "holdout":
        return KIND_HOLDOUT, 1
    plain_wf = (
        mode == "wf"
        and cost == "base"
        and round_id != "diag"
        and not fold_scales_from
        and not perturb
        and not no_universe
    )
    if plain_wf:
        return KIND_WF, 1
    return KIND_DIAGNOSTIC, 0


def resolve_trials(kind: str, scale: str) -> int:
    """`--scale auto` 比较三档尺度，计 3 次试验；固定尺度计 1 次；诊断不计（设计 §7.4 第 2 条）。"""
    if kind == KIND_HOLDOUT:
        return 1
    if kind == KIND_WF:
        return 3 if scale == "auto" else 1
    return 0


def read_ledger(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def _round_entry(ledger: Mapping[str, object], round_id: str) -> dict:
    research = ledger.get("research") or {}
    for item in research.get("rounds", []) or []:  # type: ignore[union-attr]
        if str(item.get("id")) == str(round_id):
            return dict(item)
    return {}


def _to_day(value: object) -> int:
    """`"2026-05-29"` / `"20260529"` / `20260529` → YYYYMMDD 整数（缺失为 0）。"""
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    text = str(value or "").replace("-", "").replace("/", "")[:8]
    return int(text) if text.isdigit() else 0


def resolve_data_end(
    ledger: Mapping[str, object], *, mode: str, final: bool, frozen: str | None
) -> tuple[int, str]:
    """决定 `data_end`：研究用 `research_end`；留出集需 `--final` + 预登记 + `holdout.used`。"""
    data = ledger.get("data") or {}
    holdout = data.get("holdout") or {}  # type: ignore[union-attr]
    research_end = _to_day(data.get("research_end"))  # type: ignore[union-attr]
    holdout_end = _to_day(holdout.get("end"))  # type: ignore[union-attr]
    prereg = str(_round_entry(ledger, "R-H").get("prereg_commit") or "")
    if mode == "holdout":
        if not final:
            raise ValueError("--mode holdout 必须同时带 --final")
        if not frozen:
            raise ValueError("--mode holdout 必须带 --frozen")
        if not prereg:
            raise ValueError("R-H 未预登记（prereg_commit 为空），不得读取留出集")
        if not bool(holdout.get("used")):  # type: ignore[union-attr]
            raise ValueError("ledger 的 holdout.used 不为 true，不得读取留出集")
        return holdout_end, "holdout"
    if final:
        if not prereg:
            raise ValueError("--final 在 R-H 未预登记时不得读取留出集")
        return holdout_end, "holdout"
    if research_end <= 0:
        raise ValueError("ledger 缺少 data.research_end")
    return research_end, "research"


@dataclass(frozen=True)
class RunPaths:
    """一次运行的产物目录。"""

    root: Path
    fold_scales_from: str | None = None


def build_strategies(
    cfg, names: Sequence[str], scale: str, module_path: str | None = None
) -> list[Strategy]:
    """按策略名实例化策略；`--strategy-module` 时全部使用该模块导出的 `Strategy`。"""
    module = importlib.import_module(module_path) if module_path else None
    out: list[Strategy] = []
    for name in names:
        if module is not None:
            cls = getattr(module, "Strategy", None)
        else:
            cls = getattr(importlib.import_module(STRATEGY_MODULES[name]), "Strategy", None)
        if cls is None:
            raise ValueError(f"策略 {name} 的模块未导出 Strategy（真实策略在任务 4 交付）")
        out.append(cls(cfg, scale))
    return out


def perturb_config(
    raw: Mapping[str, object], *, strategy: str, scale: str, param: str, delta: float
) -> dict:
    """按 `--perturb <参数>=<±0.2>` 生成扰动后的配置（设计 §7.4 第 3 条，只允许 ±20%）。"""
    body = copy.deepcopy(dict(raw))
    block = body["strategies"][strategy]["params"][scale]  # type: ignore[index]
    if param not in block:
        raise ValueError(f"策略 {strategy}/{scale} 没有可扰动参数 {param!r}")
    value = block[param]
    is_int = isinstance(value, int) and not isinstance(value, bool)
    block[param] = perturb_value(value, perturb_direction(delta), is_int=is_int)
    # 设计 §7.4 第 3 条：D 的 RSI 多头阈值与空头阈值联动（空头 = 100 − 多头），
    # 只扰动多头阈值时同步更新空头阈值，否则参数平原诊断会得到不一致的参数组合。
    if str(strategy) == "D" and str(param) == "rsi_long" and "rsi_short" in block:
        block["rsi_short"] = 100 - block["rsi_long"]
    return body


def perturbation_scales(scale: str) -> list[str]:
    """扰动应作用的参数块（设计 §7.4 第 2、4 条）。

    固定尺度（`conservative` / `normal` / `aggressive`）只扰该档；`auto` 与 `selected`
    的逐折尺度由运行决定，扰动必须覆盖三档同名参数，否则落在配置默认尺度块上，
    对实际使用的尺度块毫无影响（诊断失效）。
    """
    name = str(scale)
    return [name] if name in SCALES else [str(item) for item in SCALES]



def load_fold_scales(run_dir: Path) -> dict[int, str]:
    """从 wf 运行的 `meta.json` 读取逐折尺度（`--fold-scales-from` 与 `--scale selected`）。"""
    meta_path = Path(run_dir) / "meta.json"
    if not meta_path.is_file():
        raise ValueError(f"缺少 {meta_path}")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    return {int(key): str(value) for key, value in (meta.get("fold_scales") or {}).items()}


def collect_fold_cache(
    fold_dir: Path, cfg, store, products: Sequence[str]
) -> list[dict]:
    """读取本次运行的 fold 缓存条目与 S7 的期望键（设计 §7.3 S7、§7.10 P12）。

    期望键必须与 `backtest.walkforward.execute_walkforward` 写折文件用的键完全一致
    （`fold_cache_key`，含样本内预热天数）；两者口径不同会让每次 wf 运行的 S7
    误判为「缓存不一致仍被复用」（D-65）。
    """
    from backtest.walkforward import fold_cache_key

    directory = Path(fold_dir)
    if not directory.is_dir():
        return []
    expected_key = fold_cache_key(cfg, store, products)
    entries: list[dict] = []
    for path in sorted(directory.glob("fold_*.json")):
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        entries.append(
            {
                "file": path.name,
                "cache_key": str(body.get("cache_key", "")),
                "expected": expected_key,
            }
        )
    return entries


def latest_wf_run(round_id: str) -> Path | None:
    """该轮次最近一次 wf 运行目录（用于 `--scale selected`）。"""
    base = ROOT / "runs" / str(round_id)
    if not base.is_dir():
        return None
    runs = sorted(path for path in base.iterdir() if path.is_dir() and "-wf-" in path.name)
    return runs[-1] if runs else None


def _git_commit() -> str:
    import subprocess

    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=15, check=False,
        )
        return out.stdout.strip() or ""
    except Exception:  # noqa: BLE001 - 取不到 commit 不影响回测
        return ""


def _write_run(
    run_dir: Path,
    *,
    metrics: dict,
    trades: Sequence[Mapping[str, object]],
    equity: Sequence[Mapping[str, object]],
    meta: Mapping[str, object],
    config_dir: Path,
) -> None:
    """写 `config_snapshot/`、`metrics.json`、`trades.csv`、`equity.csv`、`meta.json`。"""
    import pandas as pd

    run_dir.mkdir(parents=True, exist_ok=True)
    snapshot = run_dir / "config_snapshot"
    snapshot.mkdir(exist_ok=True)
    for name in ("settings.toml", "universe.toml", "strategies.toml", "costs.toml"):
        source = Path(config_dir) / name
        if source.is_file():
            shutil.copy2(source, snapshot / name)
    (run_dir / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2, default=float), encoding="utf-8"
    )
    pd.DataFrame(list(trades)).to_csv(run_dir / "trades.csv", index=False, encoding="utf-8")
    pd.DataFrame(list(equity)).to_csv(run_dir / "equity.csv", index=False, encoding="utf-8")
    (run_dir / "meta.json").write_text(
        json.dumps(dict(meta), ensure_ascii=False, indent=2, default=float), encoding="utf-8"
    )


def research_window_days(
    ledger: Mapping[str, object], calendar_days: Sequence[int], data_end: int
) -> list[int]:
    """研究窗口的交易日：`[ledger.data.research_start, data_end]`（设计 §3.10 第 6 条、§7.1）。

    研究窗口固定，不随最晚上市品种收缩（P11）；品种在可交易起点之前不参与，由预热规则自然处理。
    """
    data = ledger.get("data") or {}
    start = _to_day(data.get("research_start"))  # type: ignore[union-attr]
    if start <= 0:
        start = int(min(calendar_days)) if calendar_days else 0
    return [int(day) for day in calendar_days if int(start) <= int(day) <= int(data_end)]


def apply_variant_config(raw: Mapping[str, object], path: str | Path) -> dict:
    """变体轮次配置：目录内只允许 `strategies.toml`，只覆盖策略参数（计划 4 第 5 步）。"""
    import tomllib

    variant = Path(path)
    if not variant.is_dir():
        raise ValueError(f"--config-dir 目录不存在：{variant}")
    names = sorted(item.name for item in variant.iterdir() if item.is_file())
    if names != ["strategies.toml"]:
        raise ValueError("--config-dir 目录内只允许 strategies.toml")
    with (variant / "strategies.toml").open("rb") as handle:
        data = tomllib.load(handle)
    body = dict(raw)
    body["strategies"] = data
    return body


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="本地事件驱动 1H 回测（设计 §7.1–§7.5）")
    parser.add_argument("--round", default="diag", help="轮次 ID 或 diag")
    parser.add_argument("--strategies", default="A", help="逗号分隔的策略名，如 A,B")
    parser.add_argument("--scale", default="auto", choices=(*SCALES, "auto", "selected"))
    parser.add_argument("--mode", default="wf", choices=("wf", "single", "holdout"))
    parser.add_argument("--cost", default="base", choices=("base", "stress", "extreme"))
    parser.add_argument("--fold-scales-from", default=None, dest="fold_scales_from")
    parser.add_argument("--perturb", default=None, help="<参数>=<+0.2|-0.2>")
    parser.add_argument("--frozen", default=None)
    parser.add_argument("--final", action="store_true")
    parser.add_argument("--no-universe", action="store_true", dest="no_universe")
    parser.add_argument("--strategy-module", default=None, dest="strategy_module")
    parser.add_argument("--config-dir", default=None, dest="config_dir")
    parser.add_argument("--seed", type=int, default=0)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """执行一次回测并写入 `runs/`（命令行入口）。"""
    args = parse_args(argv)
    ledger = read_ledger(ROOT / "progress" / "ledger.json")
    try:
        data_end, scope = resolve_data_end(
            ledger, mode=args.mode, final=bool(args.final), frozen=args.frozen
        )
    except ValueError as exc:
        print(f"backtest.run: {exc}")
        return 2
    frozen_dir = (ROOT / args.frozen) if args.frozen else None
    config_dir = (frozen_dir / "config") if frozen_dir is not None else (ROOT / "config")
    raw = read_config_dir(config_dir)
    variant_path: Path | None = None
    variant_sha = ""
    if args.config_dir:
        if frozen_dir is not None:
            print("backtest.run: --config-dir 不能与 --frozen 同时使用")
            return 2
        variant_path = Path(args.config_dir)
        if not variant_path.is_absolute():
            variant_path = ROOT / variant_path
        try:
            raw = apply_variant_config(raw, variant_path)
        except ValueError as exc:
            print(f"backtest.run: {exc}")
            return 2
        from cta.config import compute_sha256

        variant_sha = compute_sha256(variant_path / "strategies.toml")
    cfg = (
        load_runtime(frozen_dir, ROOT / "config")
        if frozen_dir is not None
        else build_from_raw(raw, source=str(config_dir))
    )
    names = [item.strip() for item in str(args.strategies).split(",") if item.strip()]
    if args.perturb:
        param, _, delta = str(args.perturb).partition("=")
        for scale in perturbation_scales(args.scale):
            raw = perturb_config(raw, strategy=names[0], scale=scale, param=param, delta=delta or "+")
        cfg = build_from_raw(raw, source=str(config_dir))
    kind, _ = classify_kind(
        mode=args.mode,
        cost=args.cost,
        round_id=args.round,
        fold_scales_from=args.fold_scales_from,
        perturb=args.perturb,
        no_universe=bool(args.no_universe),
    )
    trials = resolve_trials(kind, args.scale)
    store = KlineStore(ROOT / "data")
    cost = CostModel(cfg.costs, args.cost, store.load_contracts())
    explicit = sorted(
        {
            product
            for strategy in build_strategies(cfg, names, "normal", args.strategy_module)
            for product in getattr(strategy, "PRODUCTS", ())
        }
    )
    # 规则页 C3a：真实策略不设品种白名单，作用范围为 permitted_exchanges 内的全部候选品种。
    # 测试替身（--strategy-module 且带 PRODUCTS）只跑它声明的品种。
    products = (
        explicit
        if args.strategy_module
        else sorted(set(cfg.universe.candidate_products()) | set(explicit))
    )
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = allocate_run_dir(ROOT / "runs" / str(args.round) / f"{args.scale}-{kind}-{stamp}")
    fixed_scales: dict[int, str] | None = None
    if args.fold_scales_from:
        fixed_scales = load_fold_scales(Path(args.fold_scales_from))
    selected = ""
    fold_scales: dict[int, str] = {}
    fold_ranges: list[dict] = []
    trading_days: list[int] = []
    if args.mode == "wf":
        from cta.clock import TradingCalendar

        calendar_days = list(TradingCalendar.load(store.calendar_path).days)
        days = research_window_days(ledger, calendar_days, int(data_end))
        folds = make_folds(days)
        if not folds:
            print("backtest.run: 数据不足，无法切分 Walk-Forward 折")
            return 3
        chosen = SCALES if args.scale == "auto" else (
            tuple(sorted(set(fixed_scales.values()))) if fixed_scales else (args.scale,)
        )
        outcome = execute_walkforward(
            cfg,
            store,
            lambda scale: build_strategies(cfg, names, scale, args.strategy_module),
            cost=cost,
            folds=folds,
            scales=tuple(chosen),
            out_dir=run_dir,
            no_universe=bool(args.no_universe),
            fixed_scales=fixed_scales,
            products=products,
        )
        trades, equity, stats = outcome["trades"], outcome["equity_daily"], outcome["stats"]
        metrics = outcome["metrics"]
        selected = str(outcome["selected_scale"])
        fold_scales = {int(item["index"]): str(item["selected_scale"]) for item in outcome["folds"]}
        fold_ranges = [
            {"index": int(item["index"]), "start": int(item["oos_start"]), "end": int(item["oos_end"])}
            for item in outcome["folds"]
        ]
        trading_days = list(days)
        if kind == KIND_WF:
            trials = int(outcome["trials"])
    else:
        from backtest.engine import BacktestEngine

        scale = args.scale if args.scale in SCALES else (cfg.strategies.strategies[names[0]].scale or "normal")
        strategies = build_strategies(cfg, names, scale, args.strategy_module)
        holdout_start = _to_day(((ledger.get("data") or {}).get("holdout") or {}).get("start"))
        trade_start = holdout_start if scope == "holdout" else 0
        engine = BacktestEngine(
            cfg,
            store,
            strategies,
            cost=cost,
            data_end=int(data_end),
            trade_start=trade_start or None,
            no_universe=bool(args.no_universe),
        )
        result = engine.run()
        trades, equity, stats = result.trades, result.equity_daily, result.stats
        metrics = build_metrics(trades, equity, cfg=cfg, stats=stats)
        selected = str(scale)
        from cta.clock import TradingCalendar

        all_days = list(TradingCalendar.load(store.calendar_path).days)
        first_day = first_data_day(equity, all_days)
        trading_days = [
            day
            for day in all_days
            if day >= int(first_day)
            and (not trade_start or day >= int(trade_start))
            and day <= int(data_end)
        ]
        if trading_days:
            fold_ranges = [{"index": 0, "start": int(trading_days[0]), "end": int(trading_days[-1])}]
    r_values = r_series(trades, equity)
    mc = (
        monte_carlo(r_values, seed=int(args.seed))
        if len(r_values) >= 5
        else {"trades": len(r_values), "skipped": True}
    )
    metrics.setdefault("meta", {}).update({"kind": kind, "trials": int(trials)})

    # 设计 §7.3 S1~S8：每次运行必须生成 sanity.json；S8 读取预登记文件的「预期笔数」。
    from backtest.sanity import evaluate_run, expected_trades_from_text

    expected: int | None = None
    if str(args.round) != "diag":
        prereg = ROOT / "progress" / "rounds" / f"{args.round}.md"
        if prereg.is_file():
            expected = expected_trades_from_text(prereg.read_text(encoding="utf-8"))
    fold_cache = collect_fold_cache(run_dir / "folds", cfg, store, products)
    sanity = evaluate_run(
        data_end=int(data_end),
        trades=trades,
        equity_daily=equity,
        stats=stats,
        fold_ranges=fold_ranges,
        trading_days=trading_days or None,
        expected_trades=expected,
        fold_cache=fold_cache,
    )
    metrics["meta"].update(
        {
            "sanity": sanity["verdict"],
            "flatten_events": list(stats.get("flatten_events") or []),
            "scale_usage": dict(stats.get("scale_usage") or {}),
            "scale_usage_time": dict(stats.get("scale_usage_time") or {}),
            "is_trades_by_fold": dict(stats.get("is_trades_by_fold") or {}),
            "penalty_folds": int(stats.get("penalty_folds", 0) or 0),
            "sanity_verdict": sanity["verdict"],
        }
    )
    meta = {
        "git_commit": _git_commit(),
        "data_snapshot": ((ledger.get("data") or {}).get("snapshot_dirs") or [""])[-1],
        "data_end": int(data_end),
        "data_scope": scope,
        "cost": args.cost,
        "seed": int(args.seed),
        "command": " ".join(sys.argv),
        "fee_source": cost.fee_source,
        "margin_source": cost.margin_source,
        "kind": kind,
        "trials": int(trials),
        "mode": args.mode,
        "scale": args.scale,
        "selected_scale": selected,
        "fold_scales": {str(key): value for key, value in fold_scales.items()},
        "products": products,
        "no_universe": bool(args.no_universe),
        "holdout": scope == "holdout",
        "monte_carlo": mc,
        "sanity": sanity["verdict"],
        "flatten_events": list(stats.get("flatten_events") or []),
        "scale_usage": dict(stats.get("scale_usage") or {}),
        "is_trades_by_fold": dict(stats.get("is_trades_by_fold") or {}),
        "penalty_folds": int(stats.get("penalty_folds", 0) or 0),
        "config_dir": "" if variant_path is None else str(variant_path),
        "config_dir_sha256": variant_sha,
        "folds": fold_ranges,
    }
    _write_run(run_dir, metrics=metrics, trades=trades, equity=equity, meta=meta, config_dir=config_dir)
    if variant_path is not None:
        # 设计/计划 4 第 5 步：run 目录记录变体配置副本与其 SHA256
        snapshot = run_dir / "config_snapshot" / "strategies.toml"
        shutil.copy2(variant_path / "strategies.toml", snapshot)
    # 设计 §7.3 S2/S3 与任务 4 c5：把信号漏斗按（交易日, 策略）落盘，便于核对每月 TRIGGERED。
    funnel = stats.get("funnel") or []
    (run_dir / "funnel.json").write_text(
        json.dumps(list(funnel), ensure_ascii=False, indent=2, default=float), encoding="utf-8"
    )
    (run_dir / "sanity.json").write_text(
        json.dumps(sanity, ensure_ascii=False, indent=2, default=float), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "run_dir": str(run_dir),
                "kind": kind,
                "trials": trials,
                "selected_scale": selected,
                "sanity": sanity["verdict"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())





