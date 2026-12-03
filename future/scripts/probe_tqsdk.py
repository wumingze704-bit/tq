"""免费版接口边界实测（只读）：账户一律本地模拟，不下单，每项独立超时与异常处理。

设计 §3.1 免费版接口边界；future/plan/00 第 6 步 P1~P10。
每个 `--item` 在自己的进程里运行（由 scripts/guard_run.py 限时），结果合并写入
`progress/probe/probe_<YYYYMMDD>.json`，每项 {status: ok|fail|permission_denied|timeout, detail}。
凭据只从环境变量读取，输出、日志、文件中不出现任何凭据值（规则页 K13）。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PROBE_DIR = ROOT / "progress" / "probe"
if str(ROOT) not in sys.path:  # 以 future/ 为导入根，避免依赖当前工作目录
    sys.path.insert(0, str(ROOT))
NS_PER_HOUR = 3_600_000_000_000
NS_PER_DAY = 86_400_000_000_000
# 北京时间 00:00 对应的纳秒时间戳在 UTC 日内的偏移（16 小时）。
NS_BEIJING_MIDNIGHT_IN_UTC_DAY = 16 * NS_PER_HOUR

P1_WAIT_SECONDS = 25
P5_WAIT_SECONDS = 15
P9_WAIT_SECONDS = 15

ITEM_NAMES = ("P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8", "P9", "P10", "P11")


# ---------------------------------------------------------------------------
# 公共工具
# ---------------------------------------------------------------------------
def _auth():
    """TqAuth：凭据只来自环境变量（规则页 K13）。"""
    from tqsdk import TqAuth

    user = os.environ.get("TQ_AUTH_USER", "")
    password = os.environ.get("TQ_AUTH_PASSWORD", "")
    if not user or not password:
        print("probe: 缺少环境变量 TQ_AUTH_USER / TQ_AUTH_PASSWORD", file=sys.stderr)
        raise SystemExit(2)
    return TqAuth(user, password)


def _universe() -> dict:
    """品种池与交易所：取自 config/universe.toml（设计 §4.1、§3.10）。"""
    from cta.config import load_config

    cfg = load_config(ROOT / "config")
    products = {
        name: {"exchange": product.exchange, "sector": product.sector,
               "cluster": product.cluster}
        for name, product in cfg.universe.products.items()
    }
    return {"pool": {"benchmark": list(cfg.universe.pool.benchmark),
                     "permitted_exchanges": list(cfg.universe.pool.permitted_exchanges)},
            "products": products}


def _main_symbol(name: str, exchange: str) -> str:
    return f"KQ.m@{exchange}.{name}"


def _finite(value, default: float = 0.0) -> float:
    """把可能是 None/NaN 的数值安全转成有限浮点数。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _settled_rows(frame) -> int:
    if frame is None or len(frame) == 0:
        return 0
    mask = (frame["datetime"] > 0) & frame["close"].notna()
    return int(mask.sum())


def _wait_until(api, predicate, seconds: float) -> bool:
    """等到 predicate 为真；每次 wait_update 都带 deadline（规则页 K3）。"""
    end = time.time() + seconds
    while time.time() < end:
        api.wait_update(deadline=min(end, time.time() + 5))
        if predicate():
            return True
    return False


def _beijing(series) -> pd.Series:
    """纳秒时间戳 → 北京时间（无时区）时间点（规则页 K5）。"""
    return pd.to_datetime(series, unit="ns") + pd.Timedelta(hours=8)


def _api():
    from tqsdk import TqApi, TqSim

    return TqApi(TqSim(), auth=_auth())


def _trading_days(api, start: date, end: date) -> list[date]:
    frame = api.get_trading_calendar(start_dt=start, end_dt=end)
    days = frame[frame["trading"]]["date"]
    return [item.date() if hasattr(item, "date") else item for item in days]


# ---------------------------------------------------------------------------
# P1/P2：主连 1H 与 1D 的可得长度、首末时间与槽位分布
# ---------------------------------------------------------------------------
def _slot_profile(frame) -> dict:
    """K 线起点"时:分"分布与各槽位实际持续时长（分钟，中位数）。"""
    mask = (frame["datetime"] > 0) & frame["close"].notna()
    settled = frame[mask]
    if len(settled) == 0:
        return {"settled": 0, "slot_counts": {}, "slot_minutes": {}}
    times = _beijing(settled["datetime"]).reset_index(drop=True)
    labels = times.dt.strftime("%H:%M").tolist()
    counts: dict[str, int] = {}
    for label in labels:
        counts[label] = counts.get(label, 0) + 1
    durations: dict[str, list[float]] = {}
    for index in range(len(times) - 1):
        minutes = (times.iloc[index + 1] - times.iloc[index]).total_seconds() / 60.0
        if 0 < minutes <= 120:
            durations.setdefault(labels[index], []).append(minutes)
    medians = {label: round(statistics.median(values), 1) for label, values in durations.items()}
    return {
        "settled": int(len(times)),
        "first": str(times.iloc[0]),
        "last": str(times.iloc[-1]),
        "slot_counts": dict(sorted(counts.items())),
        "slot_minutes": dict(sorted(medians.items())),
    }


def item_p1(date_tag: str) -> dict:
    uni = _universe()
    api = _api()
    detail = {"products": {}, "wait_seconds": P1_WAIT_SECONDS}
    try:
        for name in uni["pool"]["benchmark"]:
            symbol = _main_symbol(name, uni["products"][name]["exchange"])
            frame = api.get_kline_serial(symbol, 3600, data_length=8000)
            ready = _wait_until(api, lambda f=frame: _settled_rows(f) > 0, P1_WAIT_SECONDS)
            record = _slot_profile(frame)
            record.update({"symbol": symbol, "rows": int(len(frame)), "ready": ready})
            detail["products"][name] = record
    finally:
        api.close()
    ready_count = sum(1 for item in detail["products"].values() if item["ready"])
    status = "ok" if ready_count == len(uni["pool"]["benchmark"]) else "fail"
    return {"status": status, "detail": detail}


def item_p2(date_tag: str) -> dict:
    uni = _universe()
    api = _api()
    detail = {"products": {}, "wait_seconds": P1_WAIT_SECONDS}
    try:
        for name in uni["pool"]["benchmark"]:
            symbol = _main_symbol(name, uni["products"][name]["exchange"])
            frame = api.get_kline_serial(symbol, 86400, data_length=8000)
            ready = _wait_until(api, lambda f=frame: _settled_rows(f) > 0, P1_WAIT_SECONDS)
            mask = (frame["datetime"] > 0) & frame["close"].notna()
            settled = frame[mask]
            offsets = settled["datetime"] - (settled["datetime"] // NS_PER_DAY) * NS_PER_DAY
            padded = offsets == NS_BEIJING_MIDNIGHT_IN_UTC_DAY
            detail["products"][name] = {
                "symbol": symbol,
                "rows": int(len(frame)),
                "ready": ready,
                "settled": int(len(settled)),
                "first_date": str(_beijing(settled["datetime"]).iloc[0].date()) if len(settled) else "",
                "last_date": str(_beijing(settled["datetime"]).iloc[-1].date()) if len(settled) else "",
                "all_beijing_midnight": bool(len(settled) and padded.all()),
                "midnight_ratio": round(float(padded.mean()), 4) if len(settled) else 0.0,
            }
    finally:
        api.close()
    ready_count = sum(1 for item in detail["products"].values() if item["ready"])
    status = "ok" if ready_count == len(uni["pool"]["benchmark"]) else "fail"
    return {"status": status, "detail": detail}


# ---------------------------------------------------------------------------
# P3：quote 字段口径与涨跌停幅度 limit_pct
# ---------------------------------------------------------------------------
P3_FIELDS = (
    "underlying_symbol", "volume_multiple", "price_tick", "margin", "commission", "trading_time",
    "open_min_limit_order_volume", "open_min_market_order_volume", "upper_limit", "lower_limit",
    "pre_settlement", "expire_datetime", "datetime",
)


def _quote_field(quote, name: str) -> dict:
    value = getattr(quote, name, None)
    if name == "trading_time" and isinstance(value, dict):
        return {"type": "dict", "value": {key: [str(item) for item in items]
                                          for key, items in value.items()}}
    if isinstance(value, float) and not math.isfinite(value):
        return {"type": "float", "value": str(value)}
    if isinstance(value, (int, float)):
        return {"type": type(value).__name__, "value": value}
    return {"type": type(value).__name__, "value": str(value)[:200]}


def item_p3(date_tag: str) -> dict:
    """quote 字段口径与 limit_pct：先批量订阅主连与具体合约，再统一等待（K16 单会话串行）。"""
    uni = _universe()
    api = _api()
    detail = {"products": {}, "fields": list(P3_FIELDS)}
    try:
        names = sorted(uni["products"])
        quotes = {name: api.get_quote(_main_symbol(name, uni["products"][name]["exchange"]))
                  for name in names}  # rules:allow-loop-subscribe
        _wait_until(api, lambda: all(bool(q.underlying_symbol) or bool(q.datetime)
                                     for q in quotes.values()), 60)
        contracts: dict[str, object] = {}
        for name, quote in quotes.items():
            if quote.underlying_symbol:
                contracts[name] = api.get_quote(quote.underlying_symbol)  # rules:allow-loop-subscribe
        if contracts:
            _wait_until(api, lambda: all(bool(c.datetime) or _finite(c.pre_settlement) > 0
                                         for c in contracts.values()), 60)
        for name in names:
            quote = quotes[name]
            underlying = quote.underlying_symbol
            record = {field: _quote_field(quote, field) for field in P3_FIELDS}
            upper = float(quote.upper_limit or 0.0)
            pre_settlement = float(quote.pre_settlement or 0.0)
            pct = round(upper / pre_settlement - 1, 3) if (
                math.isfinite(upper) and math.isfinite(pre_settlement) and pre_settlement > 0
                and upper > 0) else None
            record["limit_pct_computed"] = pct
            record["underlying"] = underlying
            contract_quote = contracts.get(name)
            if contract_quote is not None:
                record["underlying_fields"] = {field: _quote_field(contract_quote, field)
                                               for field in P3_FIELDS}
                up = float(contract_quote.upper_limit or 0.0)
                pre = float(contract_quote.pre_settlement or 0.0)
                record["limit_pct_underlying"] = round(up / pre - 1, 3) if (
                    math.isfinite(up) and math.isfinite(pre) and pre > 0 and up > 0) else None
            else:
                record["underlying_fields"] = {}
                record["limit_pct_underlying"] = None
            detail["products"][name] = record
    finally:
        api.close()
    missing = [name for name, item in detail["products"].items()
               if not item["underlying_symbol"]["value"]]
    detail["missing_underlying"] = missing
    return {"status": "ok" if not missing else "fail", "detail": detail}


# ---------------------------------------------------------------------------
# P4：query_his_cont_quotes 的可用 n 上限与最早日期
# ---------------------------------------------------------------------------
P4_CANDIDATES = (2000, 1500, 1000, 500, 250)


def item_p4(date_tag: str) -> dict:
    uni = _universe()
    api = _api()
    symbols = [_main_symbol(name, uni["products"][name]["exchange"]) for name in uni["pool"]["benchmark"]]
    attempts: list[dict] = []
    chosen = None
    chosen_n = 0
    fully_served = False
    try:
        for n in P4_CANDIDATES:
            try:
                frame = api.query_his_cont_quotes(symbols, n)
            except Exception as exc:  # noqa: BLE001 - 记录原样错误类型
                attempts.append({"n": n, "error": f"{type(exc).__name__}: {exc}"})
                continue
            rows = int(len(frame))
            attempts.append({"n": n, "rows": rows,
                             "first": str(frame["date"].iloc[0].date()) if rows else "",
                             "last": str(frame["date"].iloc[-1].date()) if rows else ""})
            if chosen is None or rows > int(len(chosen)):
                chosen, chosen_n, fully_served = frame, n, rows >= int(n * 0.9)
            elif rows >= int(n * 0.9):
                fully_served = True
        products: dict[str, dict] = {}
        if chosen is not None:
            for name, symbol in zip(uni["pool"]["benchmark"], symbols):
                series = chosen[symbol].astype(str)
                contracts = [item for item in series.tolist() if item and item.lower() != "nan"]
                unique: list[str] = []
                for contract in contracts:
                    if not unique or unique[-1] != contract:
                        unique.append(contract)
                products[name] = {
                    "rows": int(len(series)),
                    "unique_contracts": len(set(contracts)),
                    "first": str(chosen["date"].iloc[0].date()),
                    "last": str(chosen["date"].iloc[-1].date()),
                    "recent_contracts": unique[-8:],
                }
    finally:
        api.close()
    detail = {"max_n": chosen_n, "fully_served": fully_served, "attempts": attempts,
              "products": products}
    status = "ok" if products else "fail"
    return {"status": status, "detail": detail}


# ---------------------------------------------------------------------------
# P5：历史（已下市）合约的 1H 可得性与元数据
# ---------------------------------------------------------------------------
def _load_probe(date_tag: str) -> dict:
    path = PROBE_DIR / f"probe_{date_tag}.json"
    if not path.exists():
        return {"items": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def item_p5(date_tag: str) -> dict:
    uni = _universe()
    stored = (_load_probe(date_tag).get("items", {}).get("P4", {}) or {}).get("detail", {})
    max_n = int(stored.get("max_n") or 0) or 500
    symbols = [_main_symbol(name, uni["products"][name]["exchange"]) for name in uni["pool"]["benchmark"]]
    detail = {"max_n_used": max_n, "source": "P4" if stored.get("products") else "self",
              "products": {}}
    api = _api()
    try:
        try:
            roll = api.query_his_cont_quotes(symbols, max_n)
        except Exception as exc:  # noqa: BLE001
            roll = api.query_his_cont_quotes(symbols, 250)
            detail["fallback"] = f"{type(exc).__name__}: {exc}"
        for name, symbol in zip(uni["pool"]["benchmark"], symbols):
            quote = api.get_quote(symbol)
            _wait_until(api, lambda q=quote: bool(q.underlying_symbol), 20)
            underlying = quote.underlying_symbol
            series = roll[symbol].astype(str).tolist()
            unique: list[str] = []
            for contract in series:
                if contract and contract.lower() != "nan" and contract != underlying:
                    if contract not in unique:
                        unique.append(contract)
            picked = unique[-4:]
            record: dict = {"underlying": underlying, "contracts": {}}
            for contract in picked:
                frame = api.get_kline_serial(contract, 3600, data_length=8000)
                _wait_until(api, lambda f=frame: _settled_rows(f) > 0, P5_WAIT_SECONDS)
                mask = (frame["datetime"] > 0) & frame["close"].notna()
                settled = frame[mask]
                record["contracts"][contract] = {
                    "rows": int(len(frame)),
                    "settled": int(len(settled)),
                    "first": str(_beijing(settled["datetime"]).iloc[0]) if len(settled) else "",
                    "last": str(_beijing(settled["datetime"]).iloc[-1]) if len(settled) else "",
                }
            if picked:
                try:
                    info = api.query_symbol_info(picked)
                    fields = [str(column) for column in info.columns]
                    record["symbol_info_fields"] = fields
                    record["symbol_info_rows"] = int(len(info))
                    record["symbol_info_sample"] = {
                        str(row.get("instrument_id")): {
                            key: str(row.get(key))
                            for key in ("expire_datetime", "price_tick", "volume_multiple")
                            if key in info.columns
                        }
                        for _, row in info.iterrows()
                    }
                except Exception as exc:  # noqa: BLE001
                    record["symbol_info_error"] = f"{type(exc).__name__}: {exc}"
            detail["products"][name] = record
    finally:
        api.close()
    ok = bool(detail["products"]) and all(
        item["contracts"] for item in detail["products"].values())
    return {"status": "ok" if ok else "fail", "detail": detail}


# ---------------------------------------------------------------------------
# P6：交易日历覆盖范围与字段
# ---------------------------------------------------------------------------
def item_p6(date_tag: str) -> dict:
    stored = (_load_probe(date_tag).get("items", {}).get("P1", {}) or {}).get("detail", {})
    starts = [item.get("first", "")[:10] for item in stored.get("products", {}).values()
              if item.get("first")]
    start = date.fromisoformat(min(starts)) if starts else date(2019, 1, 1)
    end = date.today() + timedelta(days=30)
    api = _api()
    try:
        frame = api.get_trading_calendar(start_dt=start, end_dt=end)
    finally:
        api.close()
    detail = {
        "start": str(start),
        "end": str(end),
        "rows": int(len(frame)),
        "columns": [str(column) for column in frame.columns],
        "trading_days": int(frame["trading"].sum()),
        "first": str(frame["date"].iloc[0].date()) if len(frame) else "",
        "last": str(frame["date"].iloc[-1].date()) if len(frame) else "",
    }
    status = "ok" if detail["rows"] > 0 and detail["trading_days"] > 0 else "fail"
    return {"status": status, "detail": detail}


# ---------------------------------------------------------------------------
# P7：付费交易状态接口权限（预期不足，原样记录报错）
# ---------------------------------------------------------------------------
def item_p7(date_tag: str) -> dict:
    uni = _universe()
    api = _api()
    try:
        quote = api.get_quote(_main_symbol(uni["pool"]["benchmark"][0], uni["products"][uni["pool"]["benchmark"][0]]["exchange"]))
        _wait_until(api, lambda q=quote: bool(q.underlying_symbol), 20)
        symbol = quote.underlying_symbol or "SHFE.rb2410"
        try:
            status = api.get_trading_status(symbol)  # rules:allow-probe
            detail = {"symbol": symbol, "result": str(status)[:500]}
            return {"status": "ok", "detail": detail}
        except Exception as exc:  # noqa: BLE001 - 原样记录报错
            return {"status": "permission_denied",
                    "detail": {"symbol": symbol,
                               "error": f"{type(exc).__name__}: {str(exc)[:500]}"}}
    finally:
        api.close()


# ---------------------------------------------------------------------------
# P8：TqBacktest 权限（最近 3 个交易日、单一主连 1H）
# ---------------------------------------------------------------------------
def item_p8(date_tag: str) -> dict:
    from tqsdk import BacktestFinished, TqApi, TqBacktest, TqBacktestPermissionError, TqSim

    uni = _universe()
    symbol = _main_symbol(uni["pool"]["benchmark"][0], uni["products"][uni["pool"]["benchmark"][0]]["exchange"])
    calendar_api = _api()
    try:
        days = _trading_days(calendar_api, date.today() - timedelta(days=15), date.today())
    finally:
        calendar_api.close()
    if len(days) < 3:
        return {"status": "fail", "detail": {"error": f"交易日不足，仅 {len(days)} 天"}}
    window = days[-3:]
    start, end = window[0], window[-1]
    detail = {"symbol": symbol, "start": str(start), "end": str(end)}
    api = TqApi(TqSim(), backtest=TqBacktest(start_dt=start, end_dt=end), auth=_auth())
    steps = 0
    try:
        frame = api.get_kline_serial(symbol, 3600, data_length=200)
        deadline = time.time() + 100
        while time.time() < deadline:
            api.wait_update(deadline=time.time() + 10)
            steps += 1
            if steps > 100000:
                break
        detail["steps"] = steps
        detail["settled"] = _settled_rows(frame)
        return {"status": "timeout", "detail": detail}
    except BacktestFinished:
        detail["steps"] = steps
        return {"status": "ok", "detail": detail}
    except TqBacktestPermissionError as exc:
        detail["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        return {"status": "permission_denied", "detail": detail}
    finally:
        api.close()


# ---------------------------------------------------------------------------
# P9：TqScenario 无账户试算，与 quote.margin 对比
# ---------------------------------------------------------------------------
def item_p9(date_tag: str) -> dict:
    from tqsdk import TqScenario

    uni = _universe()
    api = _api()
    detail: dict = {"products": {}, "init_balance": 1_000_000.0}
    try:
        for name in uni["pool"]["benchmark"]:
            symbol = _main_symbol(name, uni["products"][name]["exchange"])
            quote = api.get_quote(symbol)
            _wait_until(api, lambda q=quote: bool(q.underlying_symbol), 20)
            underlying = quote.underlying_symbol
            if not underlying:
                detail["products"][name] = {"error": "underlying_symbol 为空（数据未就绪）"}
                continue
            contract = api.get_quote(underlying)
            _wait_until(api, lambda q=contract: _finite(q.last_price) > 0, 6)
            price = _finite(contract.last_price)
            price_source = "last_price"
            if price <= 0:  # 冷门远月合约当日无成交时用昨结算价试算
                price = _finite(contract.pre_settlement)
                price_source = "pre_settlement"
            if price <= 0:
                price = _finite(quote.pre_settlement)
                price_source = "main_pre_settlement"
            if price <= 0:
                detail["products"][name] = {"error": "合约价格不可用", "underlying": underlying}
                continue
            try:
                with TqScenario(api, init_balance=detail["init_balance"]) as trial:
                    before = float(trial.scenario_get_account().margin)
                    order = trial.scenario_insert_order(underlying, "BUY", "OPEN", 1, price)
                    after = float(trial.scenario_get_account().margin)
                    risk_ratio = float(trial.scenario_get_account().risk_ratio)
                detail["products"][name] = {
                    "underlying": underlying,
                    "last_price": price,
                    "price_source": price_source,
                    "quote_margin": float(contract.margin or 0.0),
                    "scenario_delta": round(after - before, 2),
                    "risk_ratio": risk_ratio,
                    "order_status": str(order.status),
                    "volume_left": int(order.volume_left),
                    "last_msg": str(order.last_msg)[:200],
                }
            except Exception as exc:  # noqa: BLE001
                detail["products"][name] = {
                    "underlying": underlying,
                    "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                }
    finally:
        api.close()
    ok = any("scenario_delta" in item for item in detail["products"].values())
    return {"status": "ok" if ok else "fail", "detail": detail}


# ---------------------------------------------------------------------------
# P10：两个 TqApi 会话同时在线
# ---------------------------------------------------------------------------
def _count_updates(api, seconds: float) -> int:
    """在给定时间内统计 wait_update 返回 True 的次数（业务数据更新次数）。"""
    end = time.time() + seconds
    count = 0
    while time.time() < end:
        if api.wait_update(deadline=min(end, time.time() + 5)):
            count += 1
    return count


def item_p10(date_tag: str) -> dict:
    from tqsdk import TqApi, TqSim

    uni = _universe()
    symbol_a = _main_symbol(uni["pool"]["benchmark"][0], uni["products"][uni["pool"]["benchmark"][0]]["exchange"])
    symbol_b = _main_symbol(uni["pool"]["benchmark"][1], uni["products"][uni["pool"]["benchmark"][1]]["exchange"])
    detail: dict = {"symbol_a": symbol_a, "symbol_b": symbol_b}
    api_a = TqApi(TqSim(), auth=_auth())
    api_b = None
    try:
        klines_a = api_a.get_kline_serial(symbol_a, 3600, data_length=10)
        detail["a_ready"] = _wait_until(api_a, lambda: _settled_rows(klines_a) > 0, 30)
        detail["a_updates_before"] = _count_updates(api_a, 10)
        api_b = TqApi(TqSim(), auth=_auth())
        quote_b = api_b.get_quote(symbol_b)
        detail["b_connected"] = _wait_until(api_b, lambda: bool(quote_b.datetime), 30)
        detail["b_datetime"] = str(quote_b.datetime)
        detail["a_updates_after"] = _count_updates(api_a, 20)
        detail["b_updates"] = _count_updates(api_b, 10)
        try:
            calendar = api_a.get_trading_calendar(start_dt=date.today(),
                                                 end_dt=date.today() + timedelta(days=5))
            detail["a_request_after_b"] = int(len(calendar))
        except Exception as exc:  # noqa: BLE001
            detail["a_request_after_b"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        detail["note"] = "非交易时段无行情更新，故以「B 建立后 A 仍能完成新请求」作为在线判据"
    finally:
        if api_b is not None:
            api_b.close()
        api_a.close()
    ok = (bool(detail.get("a_ready")) and bool(detail.get("b_connected"))
          and isinstance(detail.get("a_request_after_b"), int))
    return {"status": "ok" if ok else "fail", "detail": detail}


# ---------------------------------------------------------------------------
# P11：全市场品种发现（复用 scripts/discover_products.py，设计 §3.10 第 1~2 条）
# ---------------------------------------------------------------------------
def item_p11(date_tag: str) -> dict:
    scripts_dir = str(ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import discover_products  # noqa: PLC0415 - 延迟导入，避免主控加载时的副作用

    payload = discover_products.discover(date_tag)
    path = discover_products.write_result(date_tag, payload)
    stats = payload["stats"]
    detail = {
        "products_file": str(path.relative_to(ROOT)),
        "products": stats["products"],
        "usable": stats["usable"],
        "excluded": stats["excluded"],
        "affordable_30k": stats["affordable_30k"],
        "missing_underlying": stats["missing_underlying"],
        "unknown_sector": stats["unknown_sector"],
        "margin_budget_cny": payload["margin_budget_cny"],
    }
    ok = stats["usable"] > 0 and not stats["missing_underlying"]
    return {"status": "ok" if ok else "fail", "detail": detail}


# ---------------------------------------------------------------------------
# 入口：单项运行并把结果合并进 probe_<YYYYMMDD>.json
# ---------------------------------------------------------------------------
ITEMS = {
    "P1": item_p1, "P2": item_p2, "P3": item_p3, "P4": item_p4, "P5": item_p5,
    "P6": item_p6, "P7": item_p7, "P8": item_p8, "P9": item_p9, "P10": item_p10,
    "P11": item_p11,
}


def write_item(date_tag: str, item: str, result: dict) -> Path:
    PROBE_DIR.mkdir(parents=True, exist_ok=True)
    path = PROBE_DIR / f"probe_{date_tag}.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    data["date"] = date_tag
    data["items"] = data.get("items", {})
    data["items"][item] = dict(result)
    data["items"][item]["ts"] = datetime.now().isoformat(timespec="seconds")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TqSdk 免费版边界实测（只读）P1~P10")
    parser.add_argument("--item", required=True, choices=sorted(ITEMS))
    parser.add_argument("--date", default=datetime.now().strftime("%Y%m%d"))
    args = parser.parse_args(argv)
    started = time.time()
    try:
        result = ITEMS[args.item](args.date)
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - 单项失败不影响其他项
        result = {"status": "fail", "detail": {"error": f"{type(exc).__name__}: {str(exc)[:800]}"}}
    result.setdefault("detail", {})
    result["detail"]["elapsed_s"] = round(time.time() - started, 1)
    path = write_item(args.date, args.item, result)
    print(json.dumps({args.item: result["status"], "file": str(path.relative_to(ROOT))},
                     ensure_ascii=False))
    return 0 if result["status"] in {"ok", "permission_denied"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
