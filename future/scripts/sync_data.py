"""由原始快照构建本地 K 线库；短会话增量同步。

设计 §3.3 存储布局、§3.4 增量更新机制、§3.5 前复权、§3.7 质量校验、§3.9 数据层接口。
默认模式只读原始快照（`data/raw/<YYYYMMDD>/`），不联网；`--live-pull` 才建立短会话增量拉取（规则页 K16：
单一会话、串行、每个请求带 deadline、失败重试 ≤ 3 次，且先跑 net_preflight）。
报告写出 `data/meta/report_<日期>.json` 并复制到 `progress/data_manifest/report_<日期>.json`，只含数据统计。
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # 以 future/ 为导入根，避免依赖当前工作目录
    sys.path.insert(0, str(ROOT))

from cta.clock import TradingCalendar, from_ns  # noqa: E402
from cta.config import Config, load_research  # noqa: E402
from cta.data import bars as bars_module  # noqa: E402
from cta.data.roll import RollMap, index_symbol  # noqa: E402
from cta.data.store import BAR_COLUMNS, KlineStore, atomic_write_text  # noqa: E402
from cta.data.sync import assign_trading_day, product_of, sanitize_remote  # noqa: E402

CORR_WATCH_THRESHOLD = 0.95
MAX_ERROR_TICKS = 0.5


def _read_csv(path: Path) -> pd.DataFrame:
    if not path.is_file():
        return pd.DataFrame()
    return pd.read_csv(path, encoding="utf-8")


def _load_calendar(raw_dir: Path, store: KlineStore) -> TradingCalendar:
    source = raw_dir / "calendar.csv"
    frame = _read_csv(source)
    if frame.empty:
        raise FileNotFoundError(f"原始快照缺少交易日历：{source}")
    if "trading" not in frame.columns:
        frame = frame.assign(trading=True)
    store.save_calendar(frame)
    return TradingCalendar.from_rows([(row["date"], row["trading"]) for _, row in frame.iterrows()])


def _load_contracts(raw_dir: Path, store: KlineStore) -> dict[str, Any]:
    source = raw_dir / "contracts.json"
    if not source.is_file():
        return {}
    with source.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    store.save_contracts(data)
    return data


def _exchange_of(store: KlineStore, product: str) -> str:
    rolls = store.load_rolls(product)
    if rolls.empty:
        return ""
    return str(rolls["contract"].iloc[-1]).split(".")[0]



def _import_raw_klines(
    raw_dir: Path,
    store: KlineStore,
    calendar: TradingCalendar,
    cfg: Config,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把原始快照的 1H / 1D 文件写入本地库并做质量校验（设计 §3.4、§3.7）。"""
    reports: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for period in ("1h", "1d"):
        directory = raw_dir / "kline" / period
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.csv")):
            symbol = path.stem
            product = product_of(symbol)
            limit_pct = cfg.universe.products[product].limit_pct if product in cfg.universe.products else float("nan")
            try:
                frame = _read_csv(path)
                clean, dropped = sanitize_remote(frame, drop_forming=False)
                if clean.empty:
                    failures.append({"symbol": symbol, "period": period, "error": "空文件"})
                    continue
                clean = assign_trading_day(clean, calendar.trading_day_of)
                clean = clean.loc[:, [col for col in BAR_COLUMNS if col in clean.columns]]
                quality = bars_module.validate_bars(
                    clean,
                    is_adjusted=False,
                    limit_pct=None if pd.isna(limit_pct) else float(limit_pct),
                )
                if quality.rejected:
                    failures.append(
                        {
                            "symbol": symbol,
                            "period": period,
                            "error": "质量校验未通过",
                            "issues": [
                                {"rule": issue.rule, "level": issue.level, "detail": issue.detail}
                                for issue in quality.issues
                            ],
                        }
                    )
                    continue
                store.save_atomic(symbol, period, clean)
                reports.append(
                    {
                        "symbol": symbol,
                        "period": period,
                        "product": product,
                        "rows": int(len(clean)),
                        "first": int(clean["datetime"].iloc[0]),
                        "last": int(clean["datetime"].iloc[-1]),
                        "dropped_nan": int(dropped),
                        "issues": [
                            {"rule": issue.rule, "level": issue.level, "count": len(issue.rows)}
                            for issue in quality.issues
                        ],
                    }
                )
            except Exception as exc:  # noqa: BLE001 - 单项失败不影响其他文件
                failures.append({"symbol": symbol, "period": period, "error": f"{type(exc).__name__}: {exc}"})
    return reports, failures


def _import_rolls(raw_dir: Path, store: KlineStore) -> list[dict[str, Any]]:
    """换月表入本地库（设计 §3.5 第 1 条）。"""
    reports: list[dict[str, Any]] = []
    directory = raw_dir / "rolls"
    if not directory.is_dir():
        return reports
    for path in sorted(directory.glob("*.csv")):
        frame = _read_csv(path)
        if frame.empty or not {"trading_day", "contract"}.issubset(frame.columns):
            continue
        store.save_rolls(path.stem, frame)
        reports.append({"product": path.stem, "rolls": int(len(frame))})
    return reports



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
            stats[product] = {
                "rows": int(len(adjusted)),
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


def build_from_raw(
    raw_dir: Path,
    data_dir: Path,
    manifest_dir: Path,
    config_dir: Path,
    snapshot_date: str,
) -> dict[str, Any]:
    """只读原始快照，构建 data/kline、data/rolls、data/contracts.json、data/calendar.csv 与 data/adjusted/1h。"""
    store = KlineStore(data_dir)
    cfg = load_research(config_dir)
    calendar = _load_calendar(raw_dir, store)
    contracts = _load_contracts(raw_dir, store)
    rolls = _import_rolls(raw_dir, store)
    klines, kline_failures = _import_raw_klines(raw_dir, store, calendar, cfg)
    adjusted, adjusted_failures = _build_adjusted(store, cfg, calendar)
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
        "raw_dir": str(raw_dir),
        "calendar_days": len(calendar.days),
        "contracts": len(contracts),
        "adjust_mode": "concrete-splice",
        "rolls": rolls,
        "klines": klines,
        "adjusted": adjusted,
        "core_coverage": coverage,
        "slot_checks": slot_checks,
        "failures": kline_failures + adjusted_failures,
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
    parser.add_argument("--from-raw", default=None, help="原始快照目录 data/raw/<YYYYMMDD>")
    parser.add_argument("--live-pull", action="store_true", help="短会话增量拉取（需凭据，先跑 net_preflight）")
    parser.add_argument("--date", default=None, help="报告日期 YYYYMMDD（默认取快照目录名或今天）")
    parser.add_argument("--config", default=str(ROOT / "config"))
    parser.add_argument("--data", default=str(ROOT / "data"))
    parser.add_argument("--manifest", default=str(ROOT / "progress" / "data_manifest"))
    args = parser.parse_args(argv)

    if args.live_pull:
        reports = live_pull(Path(args.config), Path(args.data))
        print(json.dumps({"live_pull": reports}, ensure_ascii=False, indent=2))
        return 0 if all(item["ok"] for item in reports) else 1

    if not args.from_raw:
        parser.error("必须给出 --from-raw <快照目录> 或 --live-pull")
    raw_dir = Path(args.from_raw)
    snapshot_date = args.date or raw_dir.name
    report = build_from_raw(raw_dir, Path(args.data), Path(args.manifest), Path(args.config), snapshot_date)
    core_missing = [
        name for name, item in report["core_coverage"].items() if item.get("1h", 0) == 0 or item.get("1d", 0) == 0
    ]
    print(
        json.dumps(
            {
                "date": report["date"],
                "klines": len(report["klines"]),
                "failures": len(report["failures"]),
                "core_missing": core_missing,
                "watch_products": report["watch_products"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if not core_missing and not report["failures"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

