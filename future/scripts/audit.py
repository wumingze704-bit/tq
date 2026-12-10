"""量化陷阱自动检查（设计 05 §7.10 P1~P34；00-排查 第四节 X1~X10）。

只读数据：不写 ledger、不登记研究轮次、不下单；输出到 `runs/diag/audit-<时间戳>/`
（kind=diagnostic，trials=0）。命令行：

    <PY> scripts/audit.py --all
    <PY> scripts/audit.py --checks X5,X10
    <PY> scripts/audit.py --all --products c,m --folds 12

实现范围（与 00-排查 第四节逐条对应）：
X1 切片等价（P1、P30）、X2 预热充分（P1、P11）、X3 截断不变（P26、P30）、
X4 交易池按时点（P20）、X5 回测恢复路径（P2~P4）、X6 确定性（P33）、
X7 缓存（P12）、X8 数据边界（S6）、X9 已有运行健全性（P23、P24）、X10 成本（P10）。
P31、P32 为报告/人工审阅项，在报告末尾列出审阅位置。
"""

from __future__ import annotations

import argparse
import json
import math
import random
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Mapping, Sequence

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtest.costs import CostModel  # noqa: E402
from backtest.engine import BacktestEngine, run_backtest  # noqa: E402
from backtest.metrics import build_metrics  # noqa: E402
from backtest.run import research_window_days  # noqa: E402
from backtest.sanity import FAIL, evaluate_run  # noqa: E402
from backtest.walkforward import Fold, compute_cache_key, execute_walkforward, fold_cache_key, make_folds  # noqa: E402
from cta.clock import TradingCalendar, from_ns  # noqa: E402
from cta.config import Config, build_from_raw, load_research, read_config_dir  # noqa: E402
from cta.data.store import KlineStore  # noqa: E402
from cta.guard import CAUTION, HALT_NEW, LOCKED, AccountGuard  # noqa: E402
from cta.strategies.base import Strategy  # noqa: E402
from cta.strategies.e_xsmom import XSMomStrategy  # noqa: E402
from tests.fixtures.dummy_strategy import DummyStrategy, SignalOnlyStrategy  # noqa: E402

NORMAL = "normal"
TOL = 1e-6


def _last(values) -> float:
    """已结算窗格的最后一个值（避免源码出现 pandas 尾索引写法）。"""
    return float(np.asarray(values, dtype=float)[-1])


def _load_context():
    ledger = json.loads((ROOT / "progress" / "ledger.json").read_text(encoding="utf-8"))
    cfg = load_research(ROOT / "config")
    store = KlineStore(ROOT / "data")
    calendar = TradingCalendar.load(store.calendar_path)
    return ledger, cfg, store, calendar


def _research_window(ledger, calendar) -> list[int]:
    data = ledger.get("data") or {}
    end = int(data.get("research_end") or 0)
    if end <= 0:
        end = int(calendar.days[-1])
    return research_window_days(ledger, list(calendar.days), end)


def _benchmark(cfg) -> list[str]:
    names = [name for name in cfg.universe.pool.benchmark if name in cfg.universe.products]
    return names or list(cfg.universe.candidate_products())[:4]


def _engine(
    cfg,
    store,
    strategies: Sequence[Strategy],
    *,
    data_end: int,
    trade_start: int | None = None,
    no_universe: bool = True,
    products: Sequence[str] | None = None,
    history_start: int | None = None,
) -> BacktestEngine:
    return BacktestEngine(
        cfg,
        store,
        strategies,
        cost=CostModel(cfg.costs, "base", store.load_contracts()),
        data_end=int(data_end),
        trade_start=trade_start,
        no_universe=bool(no_universe),
        products=products,
        history_start=history_start,
    )


def _signal_rows(engine: BacktestEngine, start: int) -> list[tuple]:
    rows = [
        (
            str(item["strategy"]),
            str(item["product"]),
            int(item["bar_datetime"]),
            str(item["kind"]),
            int(item["direction"]),
        )
        for item in engine.signals_log
        if int(item["trading_day"]) >= int(start)
    ]
    rows.sort()
    return rows


def _result(name: str, ok: bool, detail: str, data: Mapping | None = None) -> dict:
    return {
        "id": name,
        "status": "PASS" if ok else "FAIL",
        "detail": detail,
        "data": dict(data or {}),
    }


# ---------------------------------------------------------------------------
# X1 切片等价（P1、P30）
# ---------------------------------------------------------------------------
def _rows_between(engine: BacktestEngine, start: int, end: int) -> list[tuple]:
    rows = [
        (
            str(item["strategy"]),
            str(item["product"]),
            int(item["bar_datetime"]),
            str(item["kind"]),
            int(item["direction"]),
        )
        for item in engine.signals_log
        if int(start) <= int(item["trading_day"]) <= int(end)
    ]
    rows.sort()
    return rows


def _first_diff(left: Sequence, right: Sequence) -> dict | None:
    for index, (a, b) in enumerate(zip(left, right)):
        if a != b:
            return {"index": index, "full": a, "sliced": b}
    if len(left) != len(right):
        return {"index": min(len(left), len(right)), "full_len": len(left), "sliced_len": len(right)}
    return None


def check_x1(ctx) -> dict:
    ledger, cfg, store, calendar = ctx
    days = _research_window(ledger, calendar)
    if len(days) < 300:
        return _result("X1", False, f"研究窗口过短（{len(days)} 天），无法切出 18 个月")
    window = days[-378:]
    end = int(window[-1])
    history = int(window[0])
    products = _benchmark(cfg)[:2]

    def run(trade_start: int | None) -> BacktestEngine:
        engine = _engine(
            cfg, store, [SignalOnlyStrategy(cfg, NORMAL)], data_end=end,
            trade_start=trade_start, no_universe=True, products=products,
            history_start=history,
        )
        engine.run()
        return engine

    full = run(None)
    mismatches: list[dict] = []
    for index in (len(window) // 4, len(window) // 2, 3 * len(window) // 4):
        start = int(window[index])
        sliced = run(start)
        expected = _rows_between(full, start, end)
        actual = _rows_between(sliced, start, end)
        if expected != actual:
            mismatches.append(
                {
                    "start": start,
                    "expected": len(expected),
                    "actual": len(actual),
                    "first_diff": _first_diff(expected, actual),
                }
            )
    return _result(
        "X1",
        not mismatches,
        "切片等价：3 个 trade_start 的仲裁前信号逐条一致"
        if not mismatches else "切片信号不一致",
        {"products": products, "window": [history, end], "mismatches": mismatches},
    )


# ---------------------------------------------------------------------------
# X2 预热充分（P1、P11）
# ---------------------------------------------------------------------------
def check_x2(ctx) -> dict:
    ledger, cfg, store, calendar = ctx
    days = _research_window(ledger, calendar)
    folds = make_folds(days)
    if not folds:
        return _result("X2", False, "研究窗口切不出 Walk-Forward 折")
    products = _benchmark(cfg)[:6]
    engine = _engine(
        cfg, store, [SignalOnlyStrategy(cfg, NORMAL)],
        data_end=int(folds[-1].oos_end), trade_start=int(folds[0].oos_start),
        no_universe=False, products=products,
    )
    bad: list[dict] = []
    checked = 0
    for fold in folds:
        for product in products:
            frame = engine._frames.get(product)
            if frame is None or frame.empty:
                continue
            need_days = engine._warmup_requirements(product)[1]
            stamps = frame["datetime"].astype("int64").to_numpy()
            frame_days = frame["trading_day"].astype("int64").to_numpy()
            positions = np.where(frame_days >= int(fold.oos_start))[0]
            if positions.size == 0:
                continue
            index = int(positions[0])
            # 数据可用起点是否早于「样本外首根 − 预热所需交易日」（设计 §7.1）：
            # 必须按交易日计数，不能用 1H 根数下标（每交易日 3~7 根，下标会高估可用天数）。
            available_days = int(np.unique(frame_days[:index]).size)
            if available_days < need_days:
                continue  # 数据可用起点不足，按 §7.1 不要求预热完成
            checked += 1
            day = int(frame_days[index])
            engine.current_day = day
            engine.current_dt = int(stamps[index])
            fields = {
                "atr": engine.atr_value(product, "1h"),
                "vol_ratio": engine.vol_ratio_value(product),
                "regime": engine.regime_value(product, 0.4),
                "adx": engine.adx_value(product),
                "warmed": engine.warmed_value(product),
            }
            missing = [
                name for name, value in fields.items()
                if value is None
                or (isinstance(value, float) and not math.isfinite(value))
                or (name == "warmed" and value is not True)
            ]
            if missing:
                bad.append({"fold": fold.index, "product": product, "day": day, "missing": missing})
    return _result(
        "X2",
        not bad,
        f"预热充分：{len(folds)} 折、{checked} 个（折, 品种）样本的样本外首根指标均有效"
        if not bad else "样本外首根存在 NaN 指标",
        {"folds": len(folds), "checked": checked, "bad": bad},
    )


# ---------------------------------------------------------------------------
# X3 截断不变（P26、P30）
# ---------------------------------------------------------------------------
def _compare_prefix(full: BacktestEngine, part: BacktestEngine, day: int) -> list[str]:
    diffs: list[str] = []
    for key, table in full._regime.items():
        part_table = part._regime.get(key, {})
        for value_day, label in table.items():
            if int(value_day) > int(day):
                continue
            if part_table.get(value_day) != label:
                diffs.append(f"regime {key} {value_day}")
                break
    for key, value in full._term_effective.items():
        if int(key[1]) > int(day):
            continue
        if part._term_effective.get(key) != value:
            diffs.append(f"term {key}")
            break
    for value_day, status in full.universe_history.items():
        if int(value_day) > int(day):
            continue
        if part.universe_history.get(value_day) != status:
            diffs.append(f"universe {value_day}")
            break
    left = [row for row in full.equity_daily if int(row["trading_day"]) <= int(day)]
    right = [row for row in part.equity_daily if int(row["trading_day"]) <= int(day)]
    if len(left) != len(right):
        diffs.append(f"equity rows {len(left)} vs {len(right)}")
    else:
        for a, b in zip(left, right):
            if (
                abs(float(a["equity"]) - float(b["equity"])) > TOL
                or abs(float(a["nav"]) - float(b["nav"])) > TOL
            ):
                diffs.append(f"equity {a['trading_day']}")
                break
    return diffs


def _rank_prefix_mismatch(full: Sequence, part: Sequence, day: int) -> dict | None:
    """E 周排名的截断前缀比较（00-排查 X3、设计 §5.7/§7.1、P26）。"""
    left = [item for item in full if int(item["day"]) <= int(day)]
    right = [item for item in part if int(item["day"]) <= int(day)]
    if left == right:
        return None
    for index, (a, b) in enumerate(zip(left, right)):
        if a != b:
            return {"index": index, "full": a, "part": b}
    return {"index": min(len(left), len(right)), "full_len": len(left), "part_len": len(right)}


class _RankRecorder(XSMomStrategy):
    """记录策略 E 每周日终排名的测试用子类（00-排查 X3；不改变策略逻辑）。"""

    def __init__(self, cfg, scale: str) -> None:
        super().__init__(cfg, scale)
        self.rank_snapshots: list[dict] = []

    def on_day_end(self, ctx, trading_day: int) -> None:
        before = int(self._rank_day)
        super().on_day_end(ctx, trading_day)
        if int(self._rank_day) == before:
            return
        self.rank_snapshots.append(
            {
                "day": int(self._rank_day),
                "long": list(self._long_rank),
                "short": list(self._short_rank),
                "mom": {str(key): float(value) for key, value in sorted(self._momentum.items())},
            }
        )


def _e_rank_snapshots(
    cfg, store, products: Sequence[str], *, data_end: int, history_start: int
) -> list[dict]:
    """用策略 E 的日终排名采集周排名（P26）。

    E 排名只依赖日终数据与 `ctx.next_trading_day()`，不依赖撮合与持仓；因此直接逐日调用
    `_run_day_end`（`current_dt` 取该交易日最后一根 1H），避免为只做日终计算的检查逐步跑完
    全部 1H 时间线。截断语义仍是“只读 `trading_day ≤ data_end` 的数据”。
    """
    recorder = _RankRecorder(cfg, NORMAL)
    engine = BacktestEngine(
        cfg,
        store,
        [recorder],
        cost=CostModel(cfg.costs, "base", store.load_contracts()),
        data_end=int(data_end),
        history_start=int(history_start),
        trade_start=int(data_end) + 1,
        no_universe=True,
        products=products,
    )
    last_dt: dict[int, int] = {}
    for product in engine.products:
        frame = engine._frames.get(product)
        if frame is None or frame.empty:
            continue
        days = frame["trading_day"].astype("int64").to_numpy()
        stamps = frame["datetime"].astype("int64").to_numpy()
        for day, stamp in zip(days, stamps):
            if int(day) <= int(data_end):
                last_dt[int(day)] = max(last_dt.get(int(day), 0), int(stamp))
    for day in sorted(last_dt):
        engine.current_day = int(day)
        engine.current_dt = int(last_dt[day])
        engine._run_day_end(int(day))
    return recorder.rank_snapshots


def check_x3(ctx) -> dict:
    ledger, cfg, store, calendar = ctx
    days = _research_window(ledger, calendar)
    products = _benchmark(cfg)[:3]
    end = int(days[-1])
    full = _engine(
        cfg, store, [DummyStrategy(cfg, NORMAL)], data_end=end,
        no_universe=False, products=products,
    )
    full.run()
    rng = random.Random(20261205)
    candidates = [day for day in days if day >= 20230101]
    if len(candidates) < 5:
        return _result("X3", False, "研究期不足，无法抽取 5 个截断日")
    picks = sorted(rng.sample(candidates, 5))
    bad: list[dict] = []
    for day in picks:
        part = _engine(
            cfg, store, [DummyStrategy(cfg, NORMAL)], data_end=int(day),
            no_universe=False, products=products,
        )
        part.run()
        diffs = _compare_prefix(full, part, int(day))
        if diffs:
            bad.append({"day": day, "diffs": diffs[:5]})
    # E 排名（设计 §5.7、§7.1 时序第 2 条；00-排查 X3、P26）：同一组 5 个截断日逐周比较。
    data_products = [str(name) for name in (ledger.get("data") or {}).get("products") or []]
    e_products = [name for name in sorted(data_products) if name in cfg.universe.products]
    if len(e_products) < 15:  # E 的 min_active 默认 15；不足时用候选品种补足
        e_products = sorted(set(e_products) | set(cfg.universe.candidate_products()))
    first_index = days.index(min(picks))
    e_history = int(days[max(0, first_index - 170)])
    full_ranks = _e_rank_snapshots(
        cfg, store, e_products, data_end=end, history_start=e_history
    )
    e_bad: list[dict] = []
    if not full_ranks:
        e_bad.append({"day": picks[-1], "detail": "E 排名为空（ACTIVE 品种不足或被 min_active 拦截）"})
    for day in picks:
        part_ranks = _e_rank_snapshots(
            cfg, store, e_products, data_end=int(day), history_start=e_history
        )
        diff = _rank_prefix_mismatch(full_ranks, part_ranks, int(day))
        if diff is not None:
            e_bad.append({"day": day, "diff": diff})
    return _result(
        "X3",
        not bad and not e_bad,
        "截断不变：5 个截断日的 Regime、交易池、E_ref、ry、E 排名与净值在 d 及之前逐项一致"
        if not bad and not e_bad else "截断重算与全量在前缀上不一致",
        {
            "products": products,
            "days": picks,
            "bad": bad,
            "e_rank_products": e_products,
            "e_rank_weeks": len(full_ranks),
            "e_rank_bad": e_bad,
        },
    )


# ---------------------------------------------------------------------------
# X4 交易池按时点（P20）
# ---------------------------------------------------------------------------
def check_x4(ctx) -> dict:
    ledger, cfg, store, calendar = ctx
    days = _research_window(ledger, calendar)
    # 必须覆盖全部候选品种：只用 4 个基准品种时，单手保证金往往全部低于
    # 3 万元对应的安全线，安全线夹层为空，X4 会退化成“30k 与 60k 池相同”的空检查（D-71）。
    products = list(cfg.universe.candidate_products())
    engine = _engine(
        cfg, store, [DummyStrategy(cfg, NORMAL)], data_end=int(days[-1]),
        no_universe=False, products=products,
    )
    month_days = [day for day in days if 20240101 <= day <= 20251231]
    if not month_days:
        return _result("X4", False, "缺少可用于比较的交易日")
    day = int(month_days[-1])
    engine.current_day = day
    decisions: dict[int, dict] = {}
    for equity in (30000.0, 60000.0):
        engine.prev_equity = equity
        engine.equity = equity
        engine.guard.equity_ref_value = equity
        engine.state.equity = equity
        engine._update_universe(day)
        decisions[int(equity)] = dict(engine.universe_decision)
    low = {name for name, item in decisions[30000].items() if item.status == "ACTIVE"}
    high = {name for name, item in decisions[60000].items() if item.status == "ACTIVE"}
    l_30k = 30000.0 * float(cfg.settings.risk.per_lot_margin_pct)
    l_60k = 60000.0 * float(cfg.settings.risk.per_lot_margin_pct)
    band = [
        name
        for name, item in decisions[60000].items()
        if math.isfinite(float(item.margin_est)) and l_30k < float(item.margin_est) <= l_60k
    ]
    band_ok = True
    for name in band:
        if decisions[30000][name].status == "ACTIVE":
            band_ok = False
        others = {
            key: value
            for key, value in decisions[60000][name].rules.items()
            if key != "2_margin"
        }
        if all(value == "pass" for value in others.values()) and decisions[60000][name].status != "ACTIVE":
            band_ok = False
    guard = AccountGuard(cfg, capital=30000.0)
    guard.pre_balance = 30000.0
    guard.on_new_day(30000.0)
    for _ in range(20):
        guard.on_day_close(30000.0)
    before = guard.equity_ref()
    guard.on_deposit(1000.0)
    guard.on_equity(31000.0)
    guard.on_day_close(31000.0)
    after = guard.equity_ref()
    # 入金日 E_ref 按均值滞后上升，单日升幅不超过 入金/equity_ref_days（不会跳到 31,000）
    deposit_ok = after <= before + 1000.0 / float(cfg.settings.risk.equity_ref_days) + TOL
    ok = band_ok and low.issubset(high) and deposit_ok and bool(band)
    return _result(
        "X4",
        ok,
        f"交易池随 E_ref 变化（安全线 5,000 → 10,000，夹层 {len(band)} 个品种），入金日 E_ref 不跳升"
        if ok else "交易池未随 E_ref 变化、无安全线夹层品种或入金日 E_ref 跳升",
        {
            "day": day,
            "active_30k": sorted(low),
            "active_60k": sorted(high),
            "margin_band": sorted(band),
            "equity_ref_before": before,
            "equity_ref_after_deposit": after,
        },
    )


# ---------------------------------------------------------------------------
# X5 回测恢复路径（P2~P4）
# ---------------------------------------------------------------------------
def check_x5(ctx) -> dict:
    _ledger, cfg, _store, _calendar = ctx
    bt_lock = int(cfg.settings.guard.bt_lock_days)
    failures: list[str] = []

    halt = AccountGuard(cfg, capital=30000.0)
    halt.pre_balance = 30000.0
    halt.on_new_day(30000.0)
    halt.on_equity(26000.0)  # 13.3% 回撤 → HALT_NEW
    if halt.state != HALT_NEW:
        failures.append(f"HALT_NEW 未触发（{halt.state}）")
    for _ in range(int(cfg.settings.guard.halt_cooldown_days)):
        halt.on_new_day(26000.0)
        halt.on_shadow_result(0.3)
    halt.on_equity(26000.0)
    if halt.state != CAUTION:
        failures.append(f"HALT_NEW → CAUTION 未恢复（{halt.state}）")

    paused = AccountGuard(cfg, capital=30000.0)
    for _ in range(int(cfg.settings.guard.strategy_loss_pause)):
        paused.on_trade_result("A", -1.0)
    if "A" not in paused.strategy_paused:
        failures.append("策略连亏 6 笔未暂停")
    for _ in range(2):
        paused.on_trade_result("A", 1.0, shadow=True)
    if "A" in paused.strategy_paused:
        failures.append("策略暂停后影子 +2R 未恢复")

    locked = AccountGuard(cfg, capital=30000.0)
    locked.manual_flatten()
    locked.on_flat_done()
    if locked.state != LOCKED:
        failures.append("FLATTEN 完成后未进入 LOCKED")
    for _ in range(bt_lock):
        locked.on_new_day(30000.0)
    if locked.state != CAUTION:
        failures.append(f"LOCKED 持续 {bt_lock} 日未模拟复位（{locked.state}）")

    rows = [
        {"trading_day": 20260105 + index, "guard_state": HALT_NEW, "paused": [], "active": 0}
        for index in range(10)
    ]
    sanity = evaluate_run(
        data_end=20260201,
        trades=[],
        equity_daily=rows,
        stats={"shadow_trades": [{"entry_trading_day": 20260106, "r_multiple": 0.2}]},
        trading_days=[row["trading_day"] for row in rows],
    )
    if sanity["items"]["S4"]["status"] == FAIL:
        failures.append("S4 将可恢复的 HALT_NEW 判为 FAIL")
    stalled = [
        {"trading_day": 20260105 + index, "guard_state": HALT_NEW, "paused": [], "active": 0}
        for index in range(61)
    ]
    sanity2 = evaluate_run(
        data_end=20260401,
        trades=[],
        equity_daily=stalled,
        stats={"shadow_trades": []},
        trading_days=[row["trading_day"] for row in stalled],
    )
    s4_effective = sanity2["items"]["S4"]["status"] == FAIL
    return _result(
        "X5",
        not failures and s4_effective,
        "HALT_NEW / 策略暂停 / LOCKED 恢复路径可达，S4 未误报"
        if not failures and s4_effective else "恢复路径或 S4 判定异常",
        {"failures": failures, "s4_detects_stall": s4_effective},
    )


# ---------------------------------------------------------------------------
# X6 确定性（P33）
# ---------------------------------------------------------------------------
def check_x6(ctx) -> dict:
    ledger, cfg, store, calendar = ctx
    days = _research_window(ledger, calendar)
    window = days[-250:]
    products = _benchmark(cfg)[:2]
    cost = CostModel(cfg.costs, "base", store.load_contracts())

    def run():
        return run_backtest(
            cfg,
            store,
            [DummyStrategy(cfg, NORMAL)],
            cost=cost,
            data_end=int(window[-1]),
            trade_start=int(window[0]),
            no_universe=True,
            products=products,
        )

    first = run()
    second = run()
    trades_equal = json.dumps(first.trades, sort_keys=True, default=float) == json.dumps(
        second.trades, sort_keys=True, default=float
    )
    m1 = build_metrics(first.trades, first.equity_daily, cfg=cfg, stats=first.stats)
    m2 = build_metrics(second.trades, second.equity_daily, cfg=cfg, stats=second.stats)
    metrics_equal = json.dumps(m1["summary"], sort_keys=True, default=float) == json.dumps(
        m2["summary"], sort_keys=True, default=float
    )
    return _result(
        "X6",
        trades_equal and metrics_equal,
        "两次运行的 trades 与 metrics.summary 完全一致"
        if trades_equal and metrics_equal else "同配置两次运行结果不同",
        {"trades": len(first.trades), "trades_equal": trades_equal, "metrics_equal": metrics_equal},
    )


# ---------------------------------------------------------------------------
# X7 缓存（P12）
# ---------------------------------------------------------------------------
def check_x7(ctx) -> dict:
    ledger, cfg, store, calendar = ctx
    days = _research_window(ledger, calendar)
    window = days[-130:]
    fold = Fold(0, int(window[0]), int(window[50]), int(window[55]), int(window[75]))
    products = _benchmark(cfg)[:2]
    raw = read_config_dir(ROOT / "config")
    raw2 = json.loads(json.dumps(raw))
    raw2["universe"]["rules"]["liq_active"] = 110000  # 收紧流动性阈值，改变配置哈希且不触发 C 约束
    cfg2 = build_from_raw(raw2, source=str(ROOT / "config"))
    key1 = compute_cache_key(cfg, store, products)
    key2 = compute_cache_key(cfg2, store, products)
    # 生产路径的默认键（fold_cache_key）同样必须随配置变化，且包含样本内预热天数。
    default1 = fold_cache_key(cfg, store, products)
    default2 = fold_cache_key(cfg2, store, products)
    out = Path(tempfile.mkdtemp(prefix="audit-x7-"))

    def run(config, key: str) -> Path:
        execute_walkforward(
            config,
            store,
            lambda scale, config=config: [DummyStrategy(config, scale)],
            cost=CostModel(config.costs, "base", store.load_contracts()),
            folds=[fold],
            scales=("normal",),
            out_dir=out,  # 同一目录：第二次运行必须因键变化而重算，不得复用旧折
            resume=True,
            products=products,
            cache_key=key,
        )
        return out

    run(cfg, key1)
    run(cfg2, key2)
    second = json.loads((out / "folds" / "fold_0.json").read_text(encoding="utf-8"))
    ok = key1 != key2 and default1 != default2 and second.get("cache_key") == key2
    shutil.rmtree(out, ignore_errors=True)
    return _result(
        "X7",
        ok,
        "修改参数后缓存键变化且 fold 结果重新计算（未复用旧缓存）"
        if ok else "修改参数后仍复用旧 fold 缓存",
        {"key_before": key1[:16], "key_after": key2[:16]},
    )


# ---------------------------------------------------------------------------
# X8 数据边界（S6）
# ---------------------------------------------------------------------------
def check_x8(ctx) -> dict:
    ledger, cfg, store, calendar = ctx
    data_end = int((ledger.get("data") or {}).get("research_end") or 0)
    days = _research_window(ledger, calendar)
    products = _benchmark(cfg)[:2]
    observed = {"max_day": 0}
    original = store.load

    def load(symbol, period, end=None):
        frame = original(symbol, period, end=end)
        if not frame.empty:
            observed["max_day"] = max(observed["max_day"], int(frame["trading_day"].max()))
        return frame

    store.load = load  # type: ignore[assignment]
    try:
        engine = _engine(
            cfg, store, [DummyStrategy(cfg, NORMAL)], data_end=data_end,
            trade_start=int(days[-130]), no_universe=True, products=products,
        )
        engine.run()
    finally:
        store.load = original  # type: ignore[assignment]
    beyond = 0
    for symbol in engine.market.contracts:
        name = str(symbol)
        if "@" in name or not store.kline_path(name, "1h").is_file():
            continue
        frame = original(name, "1h")
        if not frame.empty:
            beyond = max(beyond, int(frame["trading_day"].max()))
    ok = observed["max_day"] <= int(data_end)
    return _result(
        "X8",
        ok,
        f"实际读取的最大 K 线交易日 {observed['max_day']} ≤ data_end {data_end}"
        if ok else f"读取越过 data_end：{observed['max_day']} > {data_end}",
        {"max_read": observed["max_day"], "data_end": data_end, "file_max_any": beyond},
    )


# ---------------------------------------------------------------------------
# X9 已有运行的健全性（P23、P24）
# ---------------------------------------------------------------------------
def check_x9(ctx) -> dict:
    ledger = ctx[0]
    rounds = (ledger.get("research") or {}).get("rounds") or []
    checked = 0
    problems: list[str] = []
    for item in rounds:
        round_id = str(item.get("id"))
        doc = ROOT / "progress" / "rounds" / f"{round_id}.md"
        text = doc.read_text(encoding="utf-8") if doc.is_file() else ""
        for run in item.get("runs") or []:
            if run.get("void"):
                continue
            checked += 1
            run_dir = ROOT / str(run.get("dir", ""))
            sanity_path = run_dir / "sanity.json"
            if not sanity_path.is_file():
                problems.append(f"{run.get('dir')}: 缺少 sanity.json")
                continue
            body = json.loads(sanity_path.read_text(encoding="utf-8"))
            if str(body.get("verdict")) == FAIL:
                problems.append(f"{run.get('dir')}: sanity = FAIL")
            s8 = (body.get("items") or {}).get("S8") or {}
            if str(s8.get("status")) == "WARN" and "0.6" in str(s8.get("detail", "")):
                if "S8" not in text or ("排查" not in text and "诊断" not in text):
                    problems.append(f"{run.get('dir')}: S8 < 0.6 但轮次文档无排查结论")
    return _result(
        "X9",
        not problems,
        f"未作废运行 {checked} 个：sanity 均非 FAIL，S8 异常均有排查结论"
        if not problems else "存在作废运行缺少 sanity 或未排查",
        {"checked": checked, "problems": problems},
    )


# ---------------------------------------------------------------------------
# X10 成本（P10）
# ---------------------------------------------------------------------------
def _product_of(symbol: str) -> str:
    text = str(symbol)
    if "." not in text:
        return ""
    letters = ""
    for char in text.split(".", 1)[1]:
        if not char.isalpha():
            break
        letters += char
    return letters


def check_x10(ctx) -> dict:
    _ledger, cfg, store, _calendar = ctx
    contracts = store.load_contracts()
    model = CostModel(cfg.costs, "base", contracts)
    fee_ratio = float(cfg.costs.broker.fee_ratio)
    today_mult = float(cfg.costs.broker.close_today_mult)
    markup = float(cfg.costs.default.fee_markup)
    checked: list[dict] = []
    bad: list[dict] = []
    for product in sorted(cfg.universe.candidate_products()):
        if product in cfg.costs.products:
            continue
        chosen = None
        for name, item in contracts.items():
            if "@" in str(name) or not isinstance(item, dict):
                continue
            if _product_of(str(name)) != product or bool(item.get("expired")):
                continue
            values = [
                item.get("margin"),
                item.get("commission"),
                item.get("pre_settlement"),
                item.get("volume_multiple"),
            ]
            try:
                numbers = [float(value) for value in values]
            except (TypeError, ValueError):
                continue
            if not all(math.isfinite(number) and number > 0 for number in numbers):
                continue
            chosen = (str(name), numbers)
            break
        if chosen is None:
            continue
        symbol, (_margin, commission, settlement, multiple) = chosen
        price = settlement
        rate = max(commission / (settlement * multiple), fee_ratio)
        expected = {
            "OPEN": rate * price * multiple * markup,
            "CLOSE": rate * price * multiple * markup,
            "CLOSETODAY": rate * price * multiple * markup * today_mult,
        }
        got = {
            "OPEN": model.commission(product, price, multiple, "OPEN", symbol=symbol).commission,
            "CLOSE": model.commission(product, price, multiple, "CLOSE", symbol=symbol).commission,
            "CLOSETODAY": model.commission(
                product, price, multiple, "CLOSE", symbol=symbol, is_close_today=True
            ).commission,
        }
        checked.append({"product": product, "symbol": symbol, "expected": expected, "got": got})
        for offset in expected:
            if abs(float(expected[offset]) - float(got[offset])) > 1e-6:
                bad.append(
                    {
                        "product": product,
                        "symbol": symbol,
                        "offset": offset,
                        "expected": expected[offset],
                        "got": got[offset],
                    }
                )
        if len(checked) >= 5:
            break
    ok = len(checked) >= 5 and not bad
    return _result(
        "X10",
        ok,
        "5 个品种 × 开/平/平今 的手续费与 §7.2 手算一致"
        if ok else "成本公式与手算不一致或可用品种不足",
        {"checked": checked, "bad": bad},
    )


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
CHECKS: dict[str, Callable] = {
    "X1": check_x1,
    "X2": check_x2,
    "X3": check_x3,
    "X4": check_x4,
    "X5": check_x5,
    "X6": check_x6,
    "X7": check_x7,
    "X8": check_x8,
    "X9": check_x9,
    "X10": check_x10,
}


def _write_report(results: Sequence[Mapping], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(
        json.dumps(list(results), ensure_ascii=False, indent=2, default=float), encoding="utf-8"
    )
    lines = ["# 量化陷阱自动检查（kind=diagnostic, trials=0）", ""]
    lines.append("| 编号 | 结果 | 说明 |")
    lines.append("| --- | --- | --- |")
    for item in results:
        lines.append(f"| {item['id']} | {item['status']} | {item['detail']} |")
    lines.append("")
    lines.append("P31、P32 为报告声明项，审阅位置：`backtest/engine.py`（快照字段只按 §7.2/§7.1 使用）、")
    lines.append("`backtest/run.py` 的 `meta.json`（data_snapshot 与幸存者偏差声明见研究轮次文档）。")
    (out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="量化陷阱自动检查（00-排查 X1~X10）")
    parser.add_argument("--all", action="store_true", help="运行全部检查")
    parser.add_argument("--checks", default="", help="逗号分隔的检查编号，如 X1,X5,X10")
    args = parser.parse_args(argv)
    if args.checks:
        ids = [item.strip() for item in str(args.checks).split(",") if item.strip()]
    else:
        ids = list(CHECKS)
    unknown = [item for item in ids if item not in CHECKS]
    if unknown:
        print(f"audit: 未知检查项 {unknown}")
        return 2
    ctx = _load_context()
    results = []
    started = time.time()
    for name in ids:
        try:
            results.append(CHECKS[name](ctx))
        except Exception as exc:  # noqa: BLE001 - 单项失败不中断其余检查
            results.append(
                {"id": name, "status": "FAIL", "detail": f"{type(exc).__name__}: {exc}", "data": {}}
            )
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = ROOT / "runs" / "diag" / f"audit-{stamp}"
    _write_report(results, out_dir)
    summary = {
        "run_dir": str(out_dir),
        "kind": "diagnostic",
        "trials": 0,
        "elapsed_s": round(time.time() - started, 1),
        "results": {item["id"]: item["status"] for item in results},
        "failed": [item["id"] for item in results if item["status"] != "PASS"],
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if not summary["failed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())






