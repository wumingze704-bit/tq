"""原始数据快照：只追加不修改，每个品种一个会话串行取数并写清单。

设计 §3.3 存储布局、§3.4 增量更新机制、§3.5 换月表与前复权序列。
CZCE 三位合约代码在 10 年后重复，同代码 K 线会混入旧合约（实测 CZCE.RM601 含 2016 年 77 根），
因此具体合约一律按 (expire_datetime − 900 天, expire_datetime] 截取（见 progress/decisions.md DC-02）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RAW_ROOT = ROOT / "data" / "raw"
MANIFEST_DIR = ROOT / "progress" / "data_manifest"
KLINE_COLUMNS = ["datetime", "open", "high", "low", "close", "volume", "open_oi", "close_oi"]
NS_PER_DAY = 86_400_000_000_000
CONTRACT_WINDOW_DAYS = 900      # CZCE 代码十年歧义的安全回溯上限
PRODUCT_TIMEOUT_S = 1200        # 单品种上限（S-准备 第7步：一个品种超时不影响其他品种）
DATA_LENGTH = 8000
DEFAULT_MAX_N = 2000
WAIT_SECONDS = 25


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _auth():
    """TqAuth：凭据只来自环境变量（规则页 K13）。"""
    from tqsdk import TqAuth

    user = os.environ.get("TQ_AUTH_USER", "")
    password = os.environ.get("TQ_AUTH_PASSWORD", "")
    if not user or not password:
        print("snapshot: 缺少环境变量 TQ_AUTH_USER / TQ_AUTH_PASSWORD", file=sys.stderr)
        raise SystemExit(2)
    return TqAuth(user, password)


def _universe(extra: dict[str, str] | None = None) -> dict:
    """品种 → 交易所：config/universe.toml 的 [products.*]，可叠加全市场发现结果（§3.10）。"""
    from cta.config import load_config

    cfg = load_config(ROOT / "config")
    mapping = {name: {"exchange": product.exchange}
               for name, product in cfg.universe.products.items()}
    for name, exchange in (extra or {}).items():
        mapping.setdefault(name, {"exchange": exchange})
    return mapping


def _load_products_file(path: str) -> dict[str, str]:
    """读取 discover_products.py 的输出：品种 → 交易所（S-准备 第7步的品种范围）。"""
    if not path:
        return {}
    target = Path(path)
    if not target.is_absolute():
        target = ROOT / target
    payload = json.loads(target.read_text(encoding="utf-8"))
    return {name: item["exchange"] for name, item in payload.get("products", {}).items()
            if item.get("exchange") and not item.get("excluded")}


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(payload)
    os.replace(tmp, path)


def _atomic_write_text(path: Path, text: str) -> None:
    _atomic_write_bytes(path, text.encode("utf-8"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest_path(date_tag: str) -> Path:
    return MANIFEST_DIR / f"raw_{date_tag}.json"


def load_manifest(date_tag: str) -> dict:
    path = _manifest_path(date_tag)
    if not path.exists():
        return {"date": date_tag, "files": {}, "failures": [], "products": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_manifest(date_tag: str, data: dict) -> None:
    _atomic_write_text(_manifest_path(date_tag), json.dumps(data, ensure_ascii=False, indent=2))


def _wait_until(api, predicate, seconds: float = WAIT_SECONDS) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        api.wait_update(deadline=min(end, time.time() + 5))
        if predicate():
            return True
    return False


def _settled(frame) -> int:
    if frame is None or len(frame) == 0:
        return 0
    return int(((frame["datetime"] > 0) & frame["close"].notna()).sum())



# ---------------------------------------------------------------------------
# K 线清洗与落盘
# ---------------------------------------------------------------------------
def _clean(frame, duration_s: int, now_ns: int, expire_ns: int | None = None) -> pd.DataFrame:
    """只保留已结算 K 线：去填充行、去无成交 NaN 行、去掉尚未收盘的行。"""
    mask = (frame["datetime"] > 0) & frame["close"].notna()
    data = frame.loc[mask, KLINE_COLUMNS].copy()
    data = data[data["datetime"] + duration_s * 1_000_000_000 <= now_ns]
    if expire_ns:
        lower = expire_ns - CONTRACT_WINDOW_DAYS * NS_PER_DAY
        data = data[(data["datetime"] > lower) & (data["datetime"] <= expire_ns)]
    return data.reset_index(drop=True)


def _beijing_text(ns_value: int) -> str:
    return str(pd.to_datetime(ns_value, unit="ns") + pd.Timedelta(hours=8))


def _write_kline(path: Path, data: pd.DataFrame) -> dict:
    _atomic_write_text(path, data.to_csv(index=False, lineterminator="\n"))
    return {
        "rows": int(len(data)),
        "first": _beijing_text(int(data["datetime"].iloc[0])) if len(data) else "",
        "last": _beijing_text(int(data["datetime"].iloc[-1])) if len(data) else "",
        "sha256": _sha256(path),
    }


def _record(date_tag: str, manifest: dict, key: str, symbol: str, period: str,
            path: Path, meta: dict) -> None:
    manifest["files"][key] = {
        "symbol": symbol, "period": period,
        "path": str(path.relative_to(ROOT)).replace("\\", "/"), **meta,
    }
    save_manifest(date_tag, manifest)


def _recorded(manifest: dict, key: str) -> bool:
    """清单中已成功且文件仍在 → 续跑时跳过（规则页第七节第 2 条）。"""
    item = (manifest.get("files") or {}).get(key)
    if not item:
        return False
    return (ROOT / str(item.get("path", ""))).exists()


def _failure(date_tag: str, manifest: dict, product: str, symbol: str, period: str,
             exc: Exception) -> dict:
    item = {"product": product, "symbol": symbol, "period": period,
            "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    manifest["failures"].append(item)
    save_manifest(date_tag, manifest)
    return item


def _num(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _fetch(api, symbol: str, duration: int, now_ns: int, expire_ns: int | None = None):
    """订阅一次并等待到位（K3：不在循环里重复订阅），返回已结算且已截取区间的数据。"""
    frame = api.get_kline_serial(symbol, duration, data_length=DATA_LENGTH)
    ready = _wait_until(api, lambda f=frame: _settled(f) > 0)
    if not ready:
        raise RuntimeError("等待 K 线超时（25 秒无已结算数据）")
    return _clean(frame, duration, now_ns, expire_ns)


def _roll_rows(api, main_symbol: str, max_n: int) -> list[dict]:
    frame = api.query_his_cont_quotes([main_symbol], max_n)
    rows: list[dict] = []
    for _, row in frame.iterrows():
        contract = str(row[main_symbol])
        if not contract or contract.lower() == "nan":
            continue
        rows.append({"trading_day": int(row["date"].strftime("%Y%m%d")), "contract": contract})
    return rows


def _ordered_contracts(rows: list[dict]) -> list[str]:
    ordered: list[str] = []
    for row in rows:
        if row["contract"] not in ordered:
            ordered.append(row["contract"])
    return ordered


def _symbol_meta(api, contracts: list[str]) -> dict:
    info = api.query_symbol_info(contracts)
    meta: dict[str, dict] = {}
    for _, row in info.iterrows():
        contract = str(row["instrument_id"])
        meta[contract] = {
            "price_tick": _num(row.get("price_tick")),
            "volume_multiple": _num(row.get("volume_multiple")),
            "expire_datetime": _num(row.get("expire_datetime")),
            "trading_time_day": str(row.get("trading_time_day")),
            "trading_time_night": str(row.get("trading_time_night")),
            "upper_limit": _num(row.get("upper_limit")),
            "lower_limit": _num(row.get("lower_limit")),
            "pre_settlement": _num(row.get("pre_settlement")),
            "expired": bool(row.get("expired")),
            "margin": None,
            "commission": None,
        }
    return meta



# ---------------------------------------------------------------------------
# 单品种作业（独立子进程，单品种上限 1200 秒）
# ---------------------------------------------------------------------------
def run_worker(product: str, date_tag: str, max_n: int, exchange: str = "") -> int:
    from tqsdk import TqApi, TqSim

    if not exchange:
        universe = _universe()
        if product not in universe:
            print(f"snapshot: 未知品种 {product}", file=sys.stderr)
            return 2
        exchange = universe[product]["exchange"]
    main_symbol = f"KQ.m@{exchange}.{product}"
    index_symbol = f"KQ.i@{exchange}.{product}"
    raw_dir = RAW_ROOT / date_tag
    now_ns = int(time.time() * 1_000_000_000)
    manifest = load_manifest(date_tag)
    summary = {"product": product, "files": 0, "contracts": 0, "failures": []}

    api = TqApi(TqSim(), auth=_auth())
    try:
        for symbol, duration, period in ((main_symbol, 3600, "1h"),
                                         (main_symbol, 86400, "1d"),
                                         (index_symbol, 86400, "1d")):
            path = raw_dir / "kline" / period / f"{symbol}.csv"
            try:
                if _recorded(manifest, f"{period}/{symbol}"):
                    summary["files"] += 1
                    continue
                data = _fetch(api, symbol, duration, now_ns)
                if len(data) == 0:
                    raise RuntimeError("空序列")
                meta = _write_kline(path, data)
                _record(date_tag, manifest, f"{period}/{symbol}", symbol, period, path, meta)
                summary["files"] += 1
            except Exception as exc:  # noqa: BLE001 - 单个序列失败不影响其他序列
                summary["failures"].append(_failure(date_tag, manifest, product, symbol, period, exc))

        rows: list[dict] = []
        try:
            path = raw_dir / "rolls" / f"{product}.csv"
            if _recorded(manifest, f"rolls/{product}"):
                frame = pd.read_csv(path)
                rows = [{"trading_day": int(record.trading_day),
                         "contract": str(record.contract)}
                        for record in frame.itertuples()]
                summary["files"] += 1
            else:
                rows = _roll_rows(api, main_symbol, max_n)
                frame = pd.DataFrame(rows, columns=["trading_day", "contract"])
                _atomic_write_text(path, frame.to_csv(index=False, lineterminator="\n"))
                _record(date_tag, manifest, f"rolls/{product}", product, "rolls", path,
                        {"rows": int(len(frame)),
                         "first": rows[0]["trading_day"] if rows else "",
                         "last": rows[-1]["trading_day"] if rows else "",
                         "sha256": _sha256(path)})
                summary["files"] += 1
        except Exception as exc:  # noqa: BLE001
            summary["failures"].append(_failure(date_tag, manifest, product, main_symbol, "rolls", exc))

        contracts = _ordered_contracts(rows)
        summary["contracts"] = len(contracts)
        meta_path = raw_dir / "contracts.json"
        existing_meta: dict = (json.loads(meta_path.read_text(encoding="utf-8"))
                               if meta_path.exists() else {})
        try:
            if contracts and all(contract in existing_meta for contract in contracts):
                meta = {contract: existing_meta[contract] for contract in contracts}
            else:
                meta = _symbol_meta(api, contracts) if contracts else {}
        except Exception as exc:  # noqa: BLE001
            meta = {}
            summary["failures"].append(_failure(date_tag, manifest, product, product, "symbol_info", exc))

        for contract in contracts:
            item = meta.get(contract, {})
            expire = item.get("expire_datetime")
            expire_ns = int(expire * 1_000_000_000) if expire else None
            if not item.get("expired") and not item.get("margin"):
                # 未下市合约用 quote 补充当日可得的手续费与保证金（设计 §3.3 contracts.json）
                try:
                    quote = api.get_quote(contract)
                    _wait_until(api, lambda q=quote: bool(q.datetime), 10)
                    item["margin"] = _num(quote.margin)
                    item["commission"] = _num(quote.commission)
                except Exception:  # noqa: BLE001 - 元数据缺失不阻塞 K 线
                    pass
            for duration, period in ((3600, "1h"), (86400, "1d")):
                path = raw_dir / "kline" / period / f"{contract}.csv"
                try:
                    if _recorded(manifest, f"{period}/{contract}"):
                        summary["files"] += 1
                        continue
                    data = _fetch(api, contract, duration, now_ns, expire_ns)
                    if len(data) == 0:
                        raise RuntimeError("截取有效区间后为空")
                    meta_kline = _write_kline(path, data)
                    _record(date_tag, manifest, f"{period}/{contract}", contract, period,
                            path, meta_kline)
                    summary["files"] += 1
                except Exception as exc:  # noqa: BLE001
                    summary["failures"].append(
                        _failure(date_tag, manifest, product, contract, period, exc))

        if meta:
            payload = json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True)
            path = raw_dir / "contracts.json"
            existing: dict = {}
            if path.exists():
                existing = json.loads(path.read_text(encoding="utf-8"))
            existing.update(meta)
            _atomic_write_text(path, json.dumps(existing, ensure_ascii=False,
                                                indent=2, sort_keys=True))
            summary["contracts_meta"] = len(meta)
    finally:
        api.close()

    manifest = load_manifest(date_tag)
    manifest.setdefault("products", {})[product] = {
        "status": "ok" if not summary["failures"] else "partial",
        "files": summary["files"],
        "contracts": summary["contracts"],
        "failures": len(summary["failures"]),
    }
    save_manifest(date_tag, manifest)
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if not summary["failures"] else 1



# ---------------------------------------------------------------------------
# 交易日历与主控（一个品种一个子进程，串行；一个品种超时不影响其他品种）
# ---------------------------------------------------------------------------
def sync_calendar(date_tag: str) -> None:
    from tqsdk import TqApi, TqSim

    path = RAW_ROOT / date_tag / "calendar.csv"
    api = TqApi(TqSim(), auth=_auth())
    try:
        frame = api.get_trading_calendar(start_dt=date(2014, 1, 1),
                                         end_dt=date.today() + timedelta(days=30))
    finally:
        api.close()
    frame = frame.copy()
    frame["date"] = frame["date"].dt.strftime("%Y-%m-%d")
    _atomic_write_text(path, frame.to_csv(index=False, lineterminator="\n"))
    manifest = load_manifest(date_tag)
    _record(date_tag, manifest, "calendar", "calendar", "calendar", path,
            {"rows": int(len(frame)),
             "first": frame["date"].iloc[0] if len(frame) else "",
             "last": frame["date"].iloc[-1] if len(frame) else "",
             "sha256": _sha256(path)})


def _product_done(manifest: dict, product: str) -> bool:
    status = (manifest.get("products", {}).get(product) or {}).get("status")
    return status == "ok"


def run_all(date_tag: str, products: list[str], max_n: int,
            exchanges: dict[str, str] | None = None) -> int:
    raw_dir = RAW_ROOT / date_tag
    raw_dir.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest(date_tag)
    manifest["date"] = date_tag
    save_manifest(date_tag, manifest)
    sync_calendar(date_tag)

    script = str(Path(__file__).resolve())
    total = len(products)
    exchanges = exchanges or {}
    for index, product in enumerate(products, start=1):
        if _product_done(load_manifest(date_tag), product):
            print(f"[{index}/{total}] skip {product}（清单已完成）", flush=True)
            continue
        cmd = [sys.executable, script, "--worker", "--product", product,
               "--date", date_tag, "--max-n", str(max_n)]
        if exchanges.get(product):
            cmd += ["--exchange", exchanges[product]]
        started = time.time()
        print(f"[{index}/{total}] start {product}", flush=True)
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                  timeout=PRODUCT_TIMEOUT_S, cwd=str(ROOT))
            tail = ((proc.stdout or "").strip().splitlines() or [""])[-1][:300]
            print(f"[{index}/{total}] {product} exit={proc.returncode} "
                  f"{time.time() - started:.0f}s {tail}", flush=True)
            if proc.returncode != 0 and (proc.stderr or "").strip():
                print(f"[{index}/{total}] {product} stderr: "
                      f"{(proc.stderr or '').strip().splitlines()[-1][:300]}", flush=True)
        except subprocess.TimeoutExpired:
            current = load_manifest(date_tag)
            current.setdefault("products", {})[product] = {
                "status": "timeout", "files": 0, "contracts": 0, "failures": 1}
            current["failures"].append({"product": product, "symbol": product, "period": "all",
                                        "error": f"TimeoutExpired: 单品种超过 {PRODUCT_TIMEOUT_S} 秒"})
            save_manifest(date_tag, current)
            print(f"[{index}/{total}] {product} TIMEOUT {PRODUCT_TIMEOUT_S}s", flush=True)

    final = load_manifest(date_tag)
    files = len(final.get("files", {}))
    failures = len(final.get("failures", []))
    print(json.dumps({"date": date_tag, "files": files, "failures": failures,
                      "products": {name: item.get("status")
                                   for name, item in final.get("products", {}).items()}},
                     ensure_ascii=False), flush=True)
    return 0 if failures == 0 else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="原始数据快照（只读、可续跑）")
    parser.add_argument("--date", default=datetime.now().strftime("%Y%m%d"))
    parser.add_argument("--products", default="", help="逗号分隔；默认全部已配置品种")
    parser.add_argument("--products-file", default="",
                        help="discover_products.py 的输出（相对 future/），用于全市场品种范围")
    parser.add_argument("--max-n", type=int, default=DEFAULT_MAX_N)
    parser.add_argument("--worker", action="store_true", help="内部使用：只跑一个品种")
    parser.add_argument("--product", default="")
    parser.add_argument("--exchange", default="", help="内部使用：该品种的交易所")
    args = parser.parse_args(argv)

    if args.worker:
        if not args.product:
            print("snapshot: --worker 需要 --product", file=sys.stderr)
            return 2
        return run_worker(args.product, args.date, args.max_n, args.exchange)

    discovered = _load_products_file(args.products_file)
    exchanges = {name: item["exchange"] for name, item in discovered.items()}
    names = [item.strip() for item in args.products.split(",") if item.strip()]
    universe = _universe(exchanges)
    if not names:
        names = list(discovered) if discovered else list(universe)
    unknown = [name for name in names if name not in universe]
    if unknown:
        print(f"snapshot: 未知品种 {unknown}", file=sys.stderr)
        return 2
    return run_all(args.date, names, args.max_n,
                   {name: universe[name]["exchange"] for name in names})


if __name__ == "__main__":
    raise SystemExit(main())
