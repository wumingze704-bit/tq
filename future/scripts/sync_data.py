"""由原始快照构建本地 K 线库；短会话增量同步。

设计 §3.3 存储布局、§3.4 增量更新机制、§3.5 前复权、§3.7 质量校验、§3.9 数据层接口、§3.10 数据可用性。
默认模式只读原始快照（`data/raw/<YYYYMMDD>/`，可传多个，按日期升序合并、较新快照为准），不联网；
`--live-pull` 才建立短会话增量拉取（规则页 K16：单一会话、串行、每个请求带 deadline、失败重试 ≤ 3 次，
且先跑 net_preflight）。
报告写出 `data/meta/report_<日期>.json` 并复制到 `progress/data_manifest/report_<日期>.json`，只含数据统计：
每个品种的起止、行数、缺口、`roll_gap_fallback`，`research_start` 与 Walk-Forward 折数（§3.10 第 7 条），
以及次主力 `next_main` 的真实数据抽查（§3.2、§5.8）。
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # 以 future/ 为导入根，避免依赖当前工作目录
    sys.path.insert(0, str(ROOT))

from backtest.walkforward import make_folds  # noqa: E402
from cta.clock import TradingCalendar, from_ns  # noqa: E402
from cta.config import Config, load_research  # noqa: E402
from cta.data import bars as bars_module  # noqa: E402
from cta.data.roll import RollMap, index_symbol  # noqa: E402
from cta.data.store import BAR_COLUMNS, KlineStore, atomic_write_text  # noqa: E402
from cta.data.sync import assign_trading_day, merge_snapshot, product_of, sanitize_remote  # noqa: E402
from cta.data.term import expiry_day, local_contracts, next_main, prev_day_daily  # noqa: E402

CORR_WATCH_THRESHOLD = 0.95
MAX_ERROR_TICKS = 0.5
NEXT_MAIN_SAMPLE = 10


def _read_csv(path: Path) -> pd.DataFrame:
    if not path.is_file():
        return pd.DataFrame()
    return pd.read_csv(path, encoding="utf-8")


def _research_end_from_ledger() -> int:
    """研究区间终点：读 ledger.data.research_end（脚本层可读 progress/，cta/ 内不读）。"""
    path = ROOT / "progress" / "ledger.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return int(payload.get("data", {}).get("research_end") or 0)
    except Exception:  # noqa: BLE001 - 缺失时由调用方回退到日历最后一天
        return 0


def _load_calendar(sources: Sequence[Path], store: KlineStore) -> TradingCalendar:
    """交易日历合并：同一个日期以较新快照为准（设计 §3.4、§3.6）。"""
    frames: list[pd.DataFrame] = []
    for raw_dir in sources:
        frame = _read_csv(raw_dir / "calendar.csv")
        if frame.empty:
            continue
        if "trading" not in frame.columns:
            frame = frame.assign(trading=True)
        frames.append(frame.loc[:, ["date", "trading"]])
    if not frames:
        raise FileNotFoundError(f"原始快照缺少交易日历：{[str(path) for path in sources]}")
    merged = pd.concat(frames, ignore_index=True)
    merged["date"] = merged["date"].astype(str).str.replace("/", "-", regex=False).str.slice(0, 10)
    merged = merged.drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)
    store.save_calendar(merged)
    return TradingCalendar.from_rows([(row["date"], row["trading"]) for _, row in merged.iterrows()])


def _load_contracts(sources: Sequence[Path], store: KlineStore) -> dict[str, Any]:
    """合约元数据合并：较新快照覆盖旧值（设计 §3.3、§3.4）。"""
    merged: dict[str, Any] = {}
    for raw_dir in sources:
        source = raw_dir / "contracts.json"
        if not source.is_file():
            continue
        with source.open("r", encoding="utf-8") as handle:
            merged.update(json.load(handle))
    if merged:
        store.save_contracts(merged)
    return merged


def _exchange_of(store: KlineStore, product: str) -> str:
    rolls = store.load_rolls(product)
    if rolls.empty:
        return ""
    return str(rolls["contract"].iloc[-1]).split(".")[0]



def _import_raw_klines(
    sources: Sequence[Path],
    store: KlineStore,
    calendar: TradingCalendar,
    cfg: Config,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """把全部原始快照的 1H / 1D 文件合并写入本地库并做质量校验（设计 §3.4、§3.7）。

    `sources` 按快照日期升序；同一序列出现在多个快照中时以较新快照为准，新增行数与重叠差异行数
    逐文件记入数据报告（`--from-raw` 接受 ledger.data.snapshot_dirs 中的全部快照）。
    返回 (文件统计, 异常失败, 质量门禁拒绝)：后者按设计 §3.7"拒绝写入并记录"，不算运行失败。
    """
    entries: dict[tuple[str, str], dict[str, Any]] = {}
    failures: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for raw_dir in sources:
        for period in ("1h", "1d"):
            directory = raw_dir / "kline" / period
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.csv")):
                symbol = path.stem
                product = product_of(symbol)
                limit_pct = (
                    cfg.universe.products[product].limit_pct if product in cfg.universe.products else float("nan")
                )
                try:
                    frame = _read_csv(path)
                    clean, dropped = sanitize_remote(frame, drop_forming=False)
                    if clean.empty:
                        failures.append(
                            {"snapshot": raw_dir.name, "symbol": symbol, "period": period, "error": "空文件"}
                        )
                        continue
                    clean = assign_trading_day(clean, calendar.trading_day_of)
                    clean = clean.loc[:, [col for col in BAR_COLUMNS if col in clean.columns]]
                    merge = merge_snapshot(store.load(symbol, period), clean)
                    if merge.merged.empty:
                        failures.append(
                            {"snapshot": raw_dir.name, "symbol": symbol, "period": period, "error": "合并后为空"}
                        )
                        continue
                    quality = bars_module.validate_bars(
                        merge.merged,
                        is_adjusted=False,
                        limit_pct=None if pd.isna(limit_pct) else float(limit_pct),
                    )
                    if quality.rejected:
                        rejected.append(
                            {
                                "snapshot": raw_dir.name,
                                "symbol": symbol,
                                "period": period,
                                "error": "质量校验未通过（拒绝写入）",
                                "issues": [
                                    {"rule": issue.rule, "level": issue.level, "detail": issue.detail}
                                    for issue in quality.issues
                                ],
                            }
                        )
                        continue
                    store.save_atomic(symbol, period, merge.merged)
                    entry = entries.setdefault(
                        (symbol, period),
                        {
                            "symbol": symbol,
                            "period": period,
                            "product": product,
                            "rows": 0,
                            "first": 0,
                            "last": 0,
                            "dropped_nan": 0,
                            "added_rows": 0,
                            "overlap_diff": 0,
                            "snapshots": [],
                            "issues": [],
                        },
                    )
                    entry["rows"] = int(len(merge.merged))
                    entry["first"] = int(merge.merged["datetime"].min())
                    entry["last"] = int(merge.merged["datetime"].max())
                    entry["dropped_nan"] += int(dropped)
                    entry["added_rows"] += int(merge.added_rows)
                    entry["overlap_diff"] = max(int(entry["overlap_diff"]), int(merge.overlap_diff))
                    entry["snapshots"].append(
                        {
                            "snapshot": raw_dir.name,
                            "rows": int(len(clean)),
                            "added_rows": int(merge.added_rows),
                            "overlap_diff": int(merge.overlap_diff),
                            "gaps": [[int(a), int(b)] for a, b in merge.gaps],
                            "dropped_nan": int(dropped),
                        }
                    )
                    entry["issues"] = [
                        {"rule": issue.rule, "level": issue.level, "count": len(issue.rows)}
                        for issue in quality.issues
                    ]
                except Exception as exc:  # noqa: BLE001 - 单项失败不影响其他文件
                    failures.append(
                        {
                            "snapshot": raw_dir.name,
                            "symbol": symbol,
                            "period": period,
                            "error": f"{type(exc).__name__}: {exc}",
                        }
                    )
    return [entries[key] for key in sorted(entries)], failures, rejected


def _import_rolls(sources: Sequence[Path], store: KlineStore) -> list[dict[str, Any]]:
    """换月表合并入本地库：同一交易日以较新快照为准（设计 §3.5 第 1 条、§3.4）。"""
    reports: dict[str, dict[str, Any]] = {}
    for raw_dir in sources:
        directory = raw_dir / "rolls"
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.csv")):
            frame = _read_csv(path)
            if frame.empty or not {"trading_day", "contract"}.issubset(frame.columns):
                continue
            product = path.stem
            local = store.load_rolls(product)
            incoming = frame.loc[:, ["trading_day", "contract"]].copy()
            incoming["trading_day"] = incoming["trading_day"].astype("int64")
            incoming["contract"] = incoming["contract"].astype(str)
            merged = pd.concat([local, incoming], ignore_index=True)
            merged = (
                merged.drop_duplicates("trading_day", keep="last")
                .sort_values("trading_day")
                .reset_index(drop=True)
            )
            store.save_rolls(product, merged)
            reports[product] = {
                "product": product,
                "rolls": int(len(merged)),
                "added_rows": int(len(merged) - len(local)),
            }
    return [reports[key] for key in sorted(reports)]



def _correlation_with_index(store: KlineStore, product: str, rollmap: RollMap) -> float | None:
    """复权主连与 KQ.i@ 指数的日收益相关系数（真实价格计算，设计 §3.5 第 6 条）。"""
    exchange = rollmap.exchange_for(product)
    index_frame = store.load(index_symbol(product, exchange), "1d")
    if index_frame.empty:
        return None
    index_returns = index_frame.set_index("trading_day")["close"].astype(float).pct_change()
    real_returns = rollmap.real_daily_returns(product, "1d", end=None)
    merged = pd.concat([index_returns.rename("index"), real_returns.rename("real")], axis=1).dropna()
    if len(merged) < 20 or merged["index"].std() == 0 or merged["real"].std() == 0:
        return None
    return float(merged["index"].corr(merged["real"]))


def _build_adjusted(store: KlineStore, cfg: Config, calendar: TradingCalendar) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """重算复权序列写 `data/adjusted/1h`，并给出一致性误差、缺口、换月核对与 KQ.i@ 相关性（设计 §3.5、§3.9）。"""
    stats: dict[str, Any] = {}
    failures: list[dict[str, Any]] = []
    for product in sorted(cfg.universe.products):
        try:
            rollmap = RollMap(store)
            adjusted = rollmap.adjusted(product, "1h", end=None)
            if adjusted.empty:
                continue
            store.save_adjusted(product, adjusted)
            error_ticks = rollmap.adjusted_consistency(product, "1h", end=None)
            corr = _correlation_with_index(store, product, rollmap)
            diagnostics = rollmap.splice_diagnostics(product, "1h", end=None)
            day_counts = diagnostics["day_counts"]
            first_day, last_day = min(day_counts), max(day_counts)
            expected_days = calendar.trading_days_between(first_day, last_day)
            missing_days = [day for day in expected_days if day not in day_counts]
            alignment = rollmap.roll_alignment(product, "1h", end=None)
            comparable = [item for item in alignment if item["kq_match"] != "missing"]
            mismatch = [
                {"trading_day": item["trading_day"], "old": item["old"], "new": item["new"], "kq_match": item["kq_match"]}
                for item in comparable
                if item["kq_match"] != "new"
            ]
            status = "OK"
            if error_ticks > MAX_ERROR_TICKS or (corr is not None and corr < CORR_WATCH_THRESHOLD):
                status = "WATCH"
            gap_stats = rollmap.roll_gap_stats(product, end=None)
            stats[product] = {
                "rows": int(len(adjusted)),
                "start": int(first_day),
                "end": int(last_day),
                "data_start": int(first_day),
                "max_error_ticks": None if error_ticks == float("inf") else round(float(error_ticks), 6),
                "corr_index": None if corr is None else round(float(corr), 6),
                "status": status,
                "dropped_zero_volume": int(diagnostics["dropped_zero_volume"]),
                "expected_slots_per_day": int(diagnostics["expected_slots_per_day"]),
                "missing_slots": int(diagnostics["missing_slots"]),
                "gap_days": int(diagnostics["gap_days"]),
                "gap_missing_slots": int(diagnostics["gap_missing_slots"]),
                "missing_days": len(missing_days),
                "missing_days_sample": missing_days[:10],
                "rolls": int(gap_stats["rolls"]),
                "roll_gap_fallback": int(gap_stats["roll_gap_fallback"]),
                "roll_gap_fallback_days": gap_stats["fallback_days"],
                "roll_events_checked": len(comparable),
                "roll_alignment_mismatch": mismatch,
            }
        except Exception as exc:  # noqa: BLE001 - 单品种失败如实记录
            failures.append({"product": product, "error": f"{type(exc).__name__}: {exc}"})
    return stats, failures


def _slot_check(
    product: str,
    frame: pd.DataFrame,
    calendar: TradingCalendar,
    sample: int = 20,
    seed: int = 7,
) -> dict[str, Any]:
    """c6：随机抽夜盘与日盘各 20 根 1H，核对交易日归属与槽位（设计 §3.6）。

    `frame` 为复权 1H 序列（列含 `datetime`、`trading_day`）；时间一律用 `cta.clock.from_ns` 解释为北京时间
    （规则页 K5）。交易日用 `TradingCalendar.trading_day_of` 重算后与序列值比对；槽位与"该品种常见槽位集合"
    比对（出现率 ≥ 50% 交易日的槽位视为标准槽位）。
    """
    if frame.empty:
        return {"product": product, "rows": 0, "note": "无 1H 数据"}
    stamps = [from_ns(int(value)) for value in frame["datetime"].astype("int64")]
    work = frame.assign(_slot=[moment.strftime("%H:%M") for moment in stamps])
    slots = work["_slot"].to_numpy()
    days = work["trading_day"].astype("int64").to_numpy()
    night = [(moment.hour >= 18) or (moment.hour < 3) for moment in stamps]
    session = [(8 <= moment.hour < 16) for moment in stamps]
    work = work.assign(_night=night, _session=session)
    day_total = max(len(set(days.tolist())), 1)
    slot_days: dict[str, set[int]] = {}
    for slot, day in zip(slots, days):
        slot_days.setdefault(str(slot), set()).add(int(day))
    standard = {slot for slot, seen in slot_days.items() if len(seen) >= 0.5 * day_total}
    rng = random.Random(seed)
    picks: list[dict[str, Any]] = []
    for label, mask in (("night", work["_night"]), ("day", work["_session"])):
        pool = work[mask]
        if pool.empty:
            continue
        positions = sorted(rng.sample(range(len(pool)), min(sample, len(pool))))
        for position in positions:
            row = pool.iloc[position]
            moment = from_ns(int(row["datetime"]))
            expected_day = int(calendar.trading_day_of(moment))
            picks.append(
                {
                    "kind": label,
                    "datetime": int(row["datetime"]),
                    "beijing_time": moment.strftime("%Y-%m-%d %H:%M"),
                    "slot": str(row["_slot"]),
                    "contract": str(row.get("contract", "")),
                    "trading_day": int(row["trading_day"]),
                    "recomputed_trading_day": expected_day,
                    "trading_day_match": int(row["trading_day"]) == expected_day,
                    # 槽位口径（设计 §3.6 数据驱动时间窗）：起点整点且落在 21:00–03:00 / 09:00–11:30 / 13:30–15:00
                    "slot_valid": moment.minute == 0
                    and (moment.hour >= 21 or moment.hour < 3 or 8 <= moment.hour < 16),
                    "slot_is_standard": str(row["_slot"]) in standard,
                }
            )
    return {
        "product": product,
        "rows": len(picks),
        "trading_day_mismatch": sum(1 for item in picks if not item["trading_day_match"]),
        "slot_mismatch": sum(1 for item in picks if not item["slot_valid"]),
        "standard_slots": sorted(standard),
        "samples": picks,
    }



CORE_PRODUCTS: tuple[str, ...] = ("c", "m", "RM", "MA", "TA", "v", "bu", "rb", "FG", "SA")


def _research_start(cfg: Config, adjusted: Mapping[str, Any]) -> int:
    """研究起点 = 基准品种复权 1H 起点（首个交易日）的中位数所在交易日（设计 §3.10 第 6 条）。

    偶数个基准品种时取中间两个中较晚的交易日，保证结果是交易日。
    """
    starts = sorted(
        int(adjusted[name]["start"])
        for name in cfg.universe.pool.benchmark
        if name in adjusted and adjusted[name].get("start")
    )
    if not starts:
        return 0
    return starts[len(starts) // 2]


def _folds_report(calendar: TradingCalendar, research_start: int, research_end: int) -> dict[str, Any]:
    """Walk-Forward 折数与各折区间（设计 §3.10 第 7 条、§7.4 第 2 条）。"""
    days = (
        calendar.trading_days_between(int(research_start), int(research_end))
        if research_start and research_end
        else []
    )
    folds = make_folds(days) if days else []
    return {
        "research_start": int(research_start),
        "research_end": int(research_end),
        "trading_days": len(days),
        "fold_count": len(folds),
        "folds": [
            {
                "index": fold.index,
                "is_start": fold.is_start,
                "is_end": fold.is_end,
                "oos_start": fold.oos_start,
                "oos_end": fold.oos_end,
            }
            for fold in folds
        ],
    }


def _merge_summary(klines: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """多快照合并统计（设计 §3.4：同一文件以较新快照为准，差异计数入报告）。"""
    per_snapshot: dict[str, dict[str, int]] = {}
    for item in klines:
        for snap in item.get("snapshots", []):
            name = str(snap["snapshot"])
            bucket = per_snapshot.setdefault(
                name, {"files": 0, "rows": 0, "added_rows": 0, "overlap_diff": 0, "gaps": 0}
            )
            bucket["files"] += 1
            bucket["rows"] += int(snap["rows"])
            bucket["added_rows"] += int(snap["added_rows"])
            bucket["overlap_diff"] += int(snap["overlap_diff"])
            bucket["gaps"] += len(snap["gaps"])
    return {
        "files": len(klines),
        "added_rows": sum(int(item.get("added_rows", 0)) for item in klines),
        "overlap_diff": sum(int(item.get("overlap_diff", 0)) for item in klines),
        "per_snapshot": per_snapshot,
    }



def _next_main_spot_check(
    store: KlineStore,
    cfg: Config,
    adjusted: Mapping[str, Any],
    calendar: TradingCalendar,
    sample: int = NEXT_MAIN_SAMPLE,
    seed: int = 20261204,
) -> dict[str, Any]:
    """c11：随机抽 (品种, 交易日) 核对次主力（设计 §3.2、§5.8、§3.10 第 4 条）。

    校验两条：次主力到期日晚于主力；其前一交易日 `close_oi` 在本地库中全部"到期晚于主力"的
    候选合约里最大（候选 = 该品种全部具体合约，不依赖已下市合约列表）。
    """
    meta = store.load_contracts()
    pool_by_product: dict[str, list[str]] = {}
    candidates: list[tuple[str, int]] = []
    for product in sorted(cfg.universe.pool.benchmark):
        stats = adjusted.get(product)
        if not stats or not stats.get("start"):
            continue
        pool_by_product[product] = local_contracts(store, product, meta)
        days = calendar.trading_days_between(int(stats["start"]), int(stats["end"]))
        window = days[len(days) // 2:] if len(days) > 1 else days
        candidates.extend((product, int(day)) for day in window[::40])
    rng = random.Random(seed)
    chosen = sorted(rng.sample(candidates, min(int(sample), len(candidates)))) if candidates else []
    samples: list[dict[str, Any]] = []
    failures = 0
    for product, day in chosen:
        main = RollMap(store).main_contract(product, day)
        pool = pool_by_product[product]
        picked = next_main(product, day, store, main_contract=main, contracts=meta, candidates=pool)
        main_expiry = expiry_day(meta, main)
        comparisons: list[dict[str, Any]] = []
        for contract in pool:
            if contract == main:
                continue
            expiry = expiry_day(meta, contract)
            bar = prev_day_daily(store, contract, day)
            if expiry is None or bar is None:
                continue
            if main_expiry is not None and expiry <= main_expiry:
                continue
            comparisons.append({"contract": contract, "expiry": expiry, "prev_close_oi": bar[3]})
        top = (
            max(comparisons, key=lambda row: (row["prev_close_oi"], row["expiry"], row["contract"]))
            if comparisons
            else None
        )
        next_expiry = None if picked is None else expiry_day(meta, picked)
        ok = bool(
            picked
            and top is not None
            and picked == top["contract"]
            and main_expiry is not None
            and next_expiry is not None
            and next_expiry > main_expiry
        )
        failures += 0 if ok else 1
        samples.append(
            {
                "product": product,
                "trading_day": int(day),
                "main": main,
                "main_expiry": main_expiry,
                "next_main": picked,
                "next_expiry": next_expiry,
                "eligible_contracts": len(comparisons),
                "max_prev_close_oi": None if top is None else top["prev_close_oi"],
                "picked_prev_close_oi": (
                    None if top is None or picked != top["contract"] else top["prev_close_oi"]
                ),
                "ok": ok,
            }
        )
    return {"seed": int(seed), "checked": len(samples), "failures": int(failures), "samples": samples}


def build_from_raw(
    raw_dirs: Sequence[Path],
    data_dir: Path,
    manifest_dir: Path,
    config_dir: Path,
    snapshot_date: str,
    research_end: int = 0,
) -> dict[str, Any]:
    """只读全部原始快照并合并，构建 data/kline、data/rolls、data/contracts.json、data/calendar.csv 与
    data/adjusted/1h（设计 §3.3–§3.5、§3.10）。

    `raw_dirs` 按快照日期升序合并（较新为准）；数据报告含每个品种的起止、`roll_gap_fallback`、
    `research_start`、Walk-Forward 折数（§3.10 第 7 条）与次主力抽查结果（c11）。
    """
    sources = sorted({Path(path) for path in raw_dirs}, key=lambda path: path.name)
    store = KlineStore(data_dir)
    cfg = load_research(config_dir)
    calendar = _load_calendar(sources, store)
    contracts = _load_contracts(sources, store)
    rolls = _import_rolls(sources, store)
    klines, kline_failures, kline_rejected = _import_raw_klines(sources, store, calendar, cfg)
    adjusted, adjusted_failures = _build_adjusted(store, cfg, calendar)
    end = int(research_end) if research_end else int(max(calendar.days))
    research = _folds_report(calendar, _research_start(cfg, adjusted), end)
    next_main_check = _next_main_spot_check(store, cfg, adjusted, calendar)
    slot_checks = {}
    for product in CORE_PRODUCTS:
        if product not in cfg.universe.products:
            continue
        frame = store.load_adjusted(product)
        if not frame.empty:
            frame["datetime"] = frame["datetime"].astype("int64")
            frame["trading_day"] = frame["trading_day"].astype("int64")
        slot_checks[product] = _slot_check(product, frame, calendar)
    coverage: dict[str, Any] = {}
    for product in CORE_PRODUCTS:
        coverage[product] = {}
        for period in ("1h", "1d"):
            symbol = f"KQ.m@{_exchange_of(store, product)}.{product}"
            frame = store.load(symbol, period)
            coverage[product][period] = int(len(frame))
    report: dict[str, Any] = {
        "date": str(snapshot_date),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "raw_dirs": [str(path) for path in sources],
        "calendar_days": len(calendar.days),
        "contracts": len(contracts),
        "adjust_mode": "concrete-splice",
        "merge": _merge_summary(klines),
        "research": research,
        "next_main_check": next_main_check,
        "rolls": rolls,
        "klines": klines,
        "adjusted": adjusted,
        "core_coverage": coverage,
        "slot_checks": slot_checks,
        "failures": kline_failures + adjusted_failures,
        "rejected": kline_rejected,
        "watch_products": sorted(name for name, item in adjusted.items() if item.get("status") == "WATCH"),
    }
    _write_report(report, data_dir, manifest_dir, snapshot_date)
    return report


def _write_report(report: Mapping[str, Any], data_dir: Path, manifest_dir: Path, snapshot_date: str) -> Path:
    """写 data/meta/report_<日期>.json 并复制到 progress/data_manifest/（设计 §3.9 报告口径）。"""
    payload = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    target = data_dir / "meta" / f"report_{snapshot_date}.json"
    atomic_write_text(target, payload)
    manifest_dir.mkdir(parents=True, exist_ok=True)
    copy = manifest_dir / f"report_{snapshot_date}.json"
    atomic_write_text(copy, payload)
    return copy



def live_pull(
    config_dir: Path,
    data_dir: Path,
    products: list[str] | None = None,
    deadline_s: int = 60,
) -> list[dict[str, Any]]:
    """短会话增量同步（设计 §3.4、规则页 K16）。

    前提：已运行 `scripts/net_preflight.py` 且凭据在环境变量中（规则页 K13）。只订阅一次、串行处理、
    每个 `wait_update` 都带 deadline；与运行中的执行器同时建会话须先由 probe P10 确认。
    """
    import os
    import time

    from tqsdk import TqApi, TqAuth, TqSim

    from cta.data.sync import DataSync

    cfg = load_research(config_dir)
    user = os.environ.get(cfg.settings.account.tq_user_env, "")
    password = os.environ.get(cfg.settings.account.tq_pass_env, "")
    if not user or not password:
        raise SystemExit("凭据不可用：缺少 TQ_AUTH_USER / TQ_AUTH_PASSWORD 环境变量（规则页 K13）")
    store = KlineStore(data_dir)
    calendar = TradingCalendar.load(store.calendar_path)
    names = products or list(cfg.universe.candidate_products())
    exchanges = {name: _exchange_of(store, name) for name in names}
    symbols = [f"KQ.m@{exchanges[name]}.{name}" for name in names if exchanges[name]]
    limit_pct = {name: cfg.universe.products[name].limit_pct for name in names if name in cfg.universe.products}
    out: list[dict[str, Any]] = []
    with TqApi(TqSim(), auth=TqAuth(user, password)) as api:
        series = [api.get_kline_serial(symbol, 3600, data_length=8000) for symbol in symbols]
        target = time.time() + int(deadline_s)
        while time.time() < target:
            api.wait_update(deadline=time.time() + 5)
            if all(len(frame) > 0 and int(frame["datetime"].iloc[-1]) > 0 for frame in series):
                break
        sync = DataSync(store, calendar.trading_day_of, limit_pct=limit_pct)
        for symbol, frame in zip(symbols, series):
            report = sync.sync(symbol, "1h", frame, drop_forming=True)
            out.append(
                {
                    "symbol": report.symbol,
                    "period": report.period,
                    "rows": report.rows,
                    "dropped_nan": report.dropped_nan,
                    "overlap_diff": report.overlap_diff,
                    "gaps": [list(gap) for gap in report.gaps],
                    "ok": report.ok,
                    "error": report.error,
                }
            )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="由原始快照构建本地库 / 短会话增量同步（设计 §3.4、§3.9）")
    parser.add_argument(
        "--from-raw",
        nargs="+",
        default=None,
        help="一个或多个原始快照目录（按日期升序合并，较新为准；通常传 ledger.data.snapshot_dirs）",
    )
    parser.add_argument("--live-pull", action="store_true", help="短会话增量拉取（需凭据，先跑 net_preflight）")
    parser.add_argument("--date", default=None, help="报告日期 YYYYMMDD（默认取最新快照目录名或今天）")
    parser.add_argument("--research-end", type=int, default=0, help="研究区间终点 YYYYMMDD（默认取 ledger.data.research_end）")
    parser.add_argument("--config", default=str(ROOT / "config"))
    parser.add_argument("--data", default=str(ROOT / "data"))
    parser.add_argument("--manifest", default=str(ROOT / "progress" / "data_manifest"))
    args = parser.parse_args(argv)

    if args.live_pull:
        reports = live_pull(Path(args.config), Path(args.data))
        print(json.dumps({"live_pull": reports}, ensure_ascii=False, indent=2))
        return 0 if all(item["ok"] for item in reports) else 1

    if not args.from_raw:
        parser.error("必须给出 --from-raw <快照目录...> 或 --live-pull")
    raw_dirs = [Path(item) for item in args.from_raw]
    snapshot_date = args.date or max(path.name for path in raw_dirs)
    report = build_from_raw(
        raw_dirs,
        Path(args.data),
        Path(args.manifest),
        Path(args.config),
        snapshot_date,
        research_end=args.research_end or _research_end_from_ledger(),
    )
    core_missing = [
        name for name, item in report["core_coverage"].items() if item.get("1h", 0) == 0 or item.get("1d", 0) == 0
    ]
    print(
        json.dumps(
            {
                "date": report["date"],
                "raw_dirs": report["raw_dirs"],
                "klines": len(report["klines"]),
                "failures": len(report["failures"]),
                "rejected": len(report.get("rejected", [])),
                "core_missing": core_missing,
                "watch_products": report["watch_products"],
                "research_start": report["research"]["research_start"],
                "research_end": report["research"]["research_end"],
                "fold_count": report["research"]["fold_count"],
                "roll_gap_fallback": {
                    name: item.get("roll_gap_fallback") for name, item in report["adjusted"].items()
                },
                "next_main_check": {
                    "checked": report["next_main_check"]["checked"],
                    "failures": report["next_main_check"]["failures"],
                },
            },
            ensure_ascii=False,
        )
    )
    ok = not core_missing and not report["failures"] and report["next_main_check"]["failures"] == 0
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

