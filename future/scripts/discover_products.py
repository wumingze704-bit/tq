"""全市场商品期货品种发现与元数据生成（设计 §3.10 第 1~3 条）。

对 `universe.toml [pool].permitted_exchanges` 的每个交易所查询主连列表，解析品种代码，
排除 `[pool].excluded_products`、期权、组合合约与非商品期货；对每个品种取当前主力的
`quote` 字段（§3.10 第 2 条），按 `05-backtest-rollout.md` §7.2 计算单手保证金估算，
并按 `02-risk.md` §4.1 的板块与初始相关性簇表写入 sector / cluster。

输出 `progress/probe/products_<YYYYMMDD>.json`，由任务 1 读取生成 `[products.*]`。
只读：账户一律 `TqSim()`，不下单（规则页 K1、K6）。凭据只从环境变量读取（K13）。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # 以 future/ 为导入根，避免依赖当前工作目录
    sys.path.insert(0, str(ROOT))

PROBE_DIR = ROOT / "progress" / "probe"
WAIT_SECONDS = 20
MARGIN_BUDGET_CNY = 5000.0          # 3 万元时单手保证金统计口径（§3.10 第 2 条、§4.4）

#: 设计 §4.1 板块与初始相关性簇（表中没有的品种：sector 留空待任务 1 归属，cluster 取品种代码）。
SECTOR_CLUSTERS: dict[str, tuple[str, tuple[str, ...]]] = {
    "黑色建材": ("成材", ("rb", "hc", "wr")),
    "黑色建材#1": ("铁矿", ("i",)),
    "黑色建材#2": ("煤焦", ("j", "jm")),
    "黑色建材#3": ("铁合金", ("SF", "SM")),
    "黑色建材#4": ("玻璃纯碱", ("FG", "SA")),
    "黑色建材#5": ("不锈钢镍", ("ss", "ni")),
    "有色金属": ("铜", ("cu",)),
    "有色金属#1": ("铝", ("al", "ao")),
    "有色金属#2": ("锌铅", ("zn", "pb")),
    "有色金属#3": ("锡", ("sn",)),
    "新能源材料": ("新能源", ("si", "lc", "ps")),
    "贵金属": ("贵金属", ("au", "ag")),
    "能源化工": ("油品", ("bu", "fu", "pg")),
    "能源化工#1": ("聚酯", ("TA", "PX", "eg", "PF")),
    "能源化工#2": ("烯烃", ("pp", "l")),
    "能源化工#3": ("煤化工", ("MA", "UR")),
    "能源化工#4": ("氯碱", ("v", "SH")),
    "能源化工#5": ("苯乙烯", ("eb",)),
    "能源化工#6": ("橡胶", ("ru", "br")),
    "农产品": ("蛋白粕", ("m", "RM")),
    "农产品#1": ("大豆", ("a", "b")),
    "农产品#2": ("油脂", ("y", "p", "OI")),
    "农产品#3": ("玉米", ("c", "cs")),
    "农产品#4": ("养殖", ("lh", "jd")),
    "农产品#5": ("果品", ("AP", "CJ")),
    "农产品#6": ("花生", ("PK",)),
    "农产品#7": ("稻麦", ("rr", "WH", "PM", "RI", "LR", "JR")),
    "农产品#8": ("菜籽", ("RS",)),
    "软商品": ("棉花", ("CF", "CY")),
    "软商品#1": ("白糖", ("SR",)),
    "软商品#2": ("纸浆", ("sp",)),
    # 设计 §4.1 表外品种（按产业链归入最近板块，cluster 取品种代码自身；归类见 decisions.md「表外品种归类」）
    "黑色建材#6": ("ZC", ("ZC",)),          # 郑煤：煤焦产业链
    "黑色建材#7": ("bb", ("bb",)),          # 胶板：建材
    "黑色建材#8": ("fb", ("fb",)),          # 纤板：建材
    "黑色建材#9": ("lg", ("lg",)),          # 原木：林产建材
    "有色金属#4": ("ad", ("ad",)),          # 铝合金：铝产业链
    "新能源材料#1": ("li", ("li",)),        # 氢氧化锂：新能源
    "贵金属#1": ("pt", ("pt",)),            # 铂
    "贵金属#2": ("pd", ("pd",)),            # 钯
    "能源化工#7": ("PL", ("PL",)),          # 丙烯：烯烃产业链
    "能源化工#8": ("PR", ("PR",)),          # 瓶片：聚酯产业链
    "能源化工#9": ("bz", ("bz",)),          # 纯苯：芳烃/苯乙烯产业链
    "农产品#9": ("SO", ("SO",)),            # 葵花籽油：油脂
    "软商品#3": ("op", ("op",)),            # 胶版纸：纸浆产业链
}

QUOTE_FIELDS = (
    "volume_multiple", "price_tick", "trading_time", "margin", "commission",
    "upper_limit", "lower_limit", "pre_settlement",
    "open_min_limit_order_volume", "open_min_market_order_volume",
)


# ---------------------------------------------------------------------------
# 公共工具
# ---------------------------------------------------------------------------
def _auth():
    """TqAuth：凭据只来自环境变量（规则页 K13）。"""
    from tqsdk import TqAuth

    user = os.environ.get("TQ_AUTH_USER", "")
    password = os.environ.get("TQ_AUTH_PASSWORD", "")
    if not user or not password:
        print("discover: 缺少环境变量 TQ_AUTH_USER / TQ_AUTH_PASSWORD", file=sys.stderr)
        raise SystemExit(2)
    return TqAuth(user, password)


def _api():
    from tqsdk import TqApi, TqSim

    return TqApi(TqSim(), auth=_auth())


def _config():
    from cta.config import load_config

    return load_config(ROOT / "config")


def _finite(value, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _wait_until(api, predicate, seconds: float = WAIT_SECONDS) -> bool:
    """等到 predicate 为真；每次 wait_update 都带 deadline（规则页 K3）。"""
    end = time.time() + seconds
    while time.time() < end:
        api.wait_update(deadline=min(end, time.time() + 5))
        if predicate():
            return True
    return False


def _sector_cluster(product: str) -> tuple[str, str]:
    for key, (cluster, members) in SECTOR_CLUSTERS.items():
        if product in members:
            return key.split("#", 1)[0], cluster
    return "", product


def _product_from_instrument(instrument: str) -> tuple[str, str]:
    """`KQ.m@SHFE.cu` → ("SHFE", "cu")（主连代码解析，设计 §3.10 第 1 条）。"""
    body = instrument.split("@", 1)[1] if "@" in instrument else instrument
    exchange, _, code = body.partition(".")
    return exchange, code


def _quote_record(quote) -> dict:
    record: dict = {}
    for field in QUOTE_FIELDS:
        value = getattr(quote, field, None)
        if field == "trading_time" and isinstance(value, dict):
            record[field] = {key: [str(item) for item in items]
                             for key, items in value.items()}
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            record[field] = value if math.isfinite(float(value)) else None
        else:
            record[field] = None if value is None else str(value)[:200]
    return record


# ---------------------------------------------------------------------------
# 品种发现
# ---------------------------------------------------------------------------
def _list_cont(api, exchange: str) -> list[tuple[str, str]]:
    """某交易所的主连列表 → [(exchange, product)]；排除期权、组合与非期货（§3.10 第 1 条）。

    `api.query_quotes(ins_class="CONT")` 返回 SymbolList（字符串列表），元素形如 `KQ.m@SHFE.cu`。
    """
    symbols = api.query_quotes(ins_class="CONT", exchange_id=exchange)
    pairs: list[tuple[str, str]] = []
    for instrument in list(symbols or []):
        code = str(instrument)
        if not code.upper().startswith("KQ.M@"):
            continue
        ex, product = _product_from_instrument(code)
        if not product:
            continue
        if (ex or exchange, product) not in pairs:
            pairs.append((ex or exchange, product))
    return pairs


def discover(date_tag: str) -> dict:
    """遍历允许交易所，逐品种取主力 quote 并计算单手保证金估算（§3.10 第 1~2 条）。

    为满足 K16（串行、单会话）与总时长限制：先订阅全部主连 quote，再统一等待
    `underlying_symbol`／`datetime` 就绪，最后统一等待具体合约的 quote；全程一个 TqApi 会话。
    """
    cfg = _config()
    pool = cfg.universe.pool
    excluded = set(pool.excluded_products)
    margin_add = float(cfg.costs.broker.margin_add)
    fee_ratio = float(cfg.costs.broker.fee_ratio)
    close_today_mult = float(cfg.costs.broker.close_today_mult)
    api = _api()
    products: dict[str, dict] = {}
    try:
        pairs: list[tuple[str, str]] = []
        for exchange in pool.permitted_exchanges:
            for pair in _list_cont(api, exchange):
                if pair not in pairs:
                    pairs.append(pair)
        quotes: dict[str, object] = {}
        for ex, product in pairs:
            if product in excluded:
                products.setdefault(product, {"exchange": ex, "excluded": True})
                continue
            quotes[product] = api.get_quote(f"KQ.m@{ex}.{product}")  # rules:allow-loop-subscribe
        _wait_until(api, lambda: all(bool(q.underlying_symbol) or bool(q.datetime)
                                     for q in quotes.values()), 90)
        contracts: dict[str, object] = {}
        for product, quote in quotes.items():
            underlying = str(quote.underlying_symbol or "")
            if underlying:
                contracts[product] = api.get_quote(underlying)  # rules:allow-loop-subscribe
        if contracts:
            _wait_until(api, lambda: all(bool(c.datetime) or _finite(c.pre_settlement) > 0
                                         for c in contracts.values()), 90)
        for ex, product in pairs:
            if product in excluded:
                continue
            quote = quotes[product]
            underlying = str(quote.underlying_symbol or "")
            record: dict = {"exchange": ex, "excluded": False,
                            "main_symbol": f"KQ.m@{ex}.{product}",
                            "underlying_symbol": underlying}
            record.update(_quote_record(contracts.get(product, quote)))
            sector, cluster = _sector_cluster(product)
            record["sector"] = sector
            record["cluster"] = cluster
            multiplier = _finite(record.get("volume_multiple"))
            pre_settlement = _finite(record.get("pre_settlement"))
            margin = _finite(record.get("margin"))
            commission = _finite(record.get("commission"))
            upper = _finite(record.get("upper_limit"))
            notional = pre_settlement * multiplier
            record["limit_pct"] = (round(upper / pre_settlement - 1, 3)
                                   if pre_settlement > 0 and upper > 0 else None)
            if notional > 0:
                record["margin_rate_exchange"] = round(margin / notional, 4)
                record["margin_est"] = round(margin + margin_add * notional, 2)
                exchange_fee_rate = commission / notional
                one_side = max(exchange_fee_rate, fee_ratio) * notional
                record["fee_one_side_est"] = round(one_side, 2)
                record["fee_roundtrip_est"] = round(one_side + close_today_mult * one_side, 2)
                record["affordable_30k"] = bool(0 < record["margin_est"] <= MARGIN_BUDGET_CNY)
            else:
                record["margin_rate_exchange"] = None
                record["margin_est"] = None
                record["fee_one_side_est"] = None
                record["fee_roundtrip_est"] = None
                record["affordable_30k"] = None
            if not underlying:
                record["error"] = "underlying_symbol 为空（数据未就绪）"
            products[product] = record
        calendar = api.get_trading_calendar(start_dt=date.today() - timedelta(days=5),
                                            end_dt=date.today() + timedelta(days=5))
        calendar_rows = int(len(calendar))
    finally:
        api.close()
    usable = {name: item for name, item in products.items()
              if not item.get("excluded") and item.get("underlying_symbol")}
    unknown_sector = sorted(name for name, item in usable.items() if not item.get("sector"))
    return {
        "date": date_tag,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "permitted_exchanges": list(pool.permitted_exchanges),
        "excluded_products": sorted(excluded),
        "broker": {"margin_add": margin_add, "fee_ratio": fee_ratio,
                   "close_today_mult": close_today_mult},
        "margin_budget_cny": MARGIN_BUDGET_CNY,
        "calendar_rows": calendar_rows,
        "products": dict(sorted(products.items())),
        "stats": {
            "products": len(products),
            "usable": len(usable),
            "excluded": sum(1 for item in products.values() if item.get("excluded")),
            "affordable_30k": sum(1 for item in usable.values() if item.get("affordable_30k")),
            "missing_underlying": sorted(
                name for name, item in products.items()
                if not item.get("excluded") and not item.get("underlying_symbol")),
            "unknown_sector": unknown_sector,
        },
    }


def write_result(date_tag: str, payload: dict) -> Path:
    PROBE_DIR.mkdir(parents=True, exist_ok=True)
    path = PROBE_DIR / f"products_{date_tag}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="全市场品种发现与元数据（只读）")
    parser.add_argument("--date", default=datetime.now().strftime("%Y%m%d"))
    args = parser.parse_args(argv)
    started = time.time()
    try:
        payload = discover(args.date)
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - 失败原样记录
        print(f"discover: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    payload["elapsed_s"] = round(time.time() - started, 1)
    path = write_result(args.date, payload)
    print(json.dumps({"products": payload["stats"], "file": str(path.relative_to(ROOT)),
                      "elapsed_s": payload["elapsed_s"]}, ensure_ascii=False))
    return 0 if payload["stats"]["usable"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

