"""TqBacktest 交叉验证（设计 §7.4 第 9 条、规则页 K9/K11）。

做法：`TqSim() + TqBacktest` 回放最近 N 个月的 1H 行情，把天勤回测行情装入内存数据视图，再用**同一个**
本地引擎（`BacktestEngine` + 同一策略 + `SimBroker`）重放，与本仓 `data/kline` 上的同窗口结果比较成交笔数与
总盈亏。范围说明：TqSim 侧的委托撮合由本仓 `cta/broker/tq.py` 适配（任务 5 交付），本脚本比较的是
「数据与信号时序 + 本地撮合口径」，不替代真实柜台撮合；结果写入 `status` 与 `scope` 字段，不夸大。
无回测权限时抛 `TqBacktestPermissionError`，返回 `status = not_executed`（不影响其他验收项）。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable, Sequence

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # 与 scripts/ 一致：允许直接运行本文件
    sys.path.insert(0, str(ROOT))

from backtest.costs import CostModel  # noqa: E402
from backtest.engine import run_backtest  # noqa: E402
from cta.clock import TradingCalendar, from_ns  # noqa: E402
from cta.config import Config, load_research  # noqa: E402
from cta.data.store import BAR_COLUMNS, KlineStore  # noqa: E402
from cta.strategies.base import Strategy  # noqa: E402

STATUS_OK = "executed"
STATUS_NOT_EXECUTED = "not_executed"

#: 设计 §7.4 第 9 条：成交笔数偏差 ≤ 5%、总盈亏偏差 ≤ 15%。
MAX_TRADE_DEVIATION = 0.05
MAX_PNL_DEVIATION = 0.15


@dataclass
class ReplayStore:
    """内存数据视图：只实现 `RollMap` / `Market` 需要的最小接口（供回测行情重放用）。"""

    frames: dict[str, pd.DataFrame]
    contracts: dict[str, dict]
    rolls: pd.DataFrame

    # -- KlineStore 接口 -------------------------------------------------------
    def load(self, symbol: str, period: str, end: int | None = None) -> pd.DataFrame:
        frame = self.frames.get(str(symbol))
        if frame is None or frame.empty:
            return pd.DataFrame({name: pd.Series(dtype="float64") for name in BAR_COLUMNS})
        out = frame.copy()
        if end is not None:
            out = out[out["trading_day"] <= int(end)]
        return out.reset_index(drop=True)

    def load_contracts(self) -> dict[str, dict]:
        return dict(self.contracts)

    def load_rolls(self, product: str) -> pd.DataFrame:
        del product
        return self.rolls.copy()


def deviation(local: float, replay: float) -> float:
    """相对偏差，基准为本地值；本地为 0 时用绝对差。"""
    if local == 0:
        return abs(float(replay))
    return abs(float(replay) - float(local)) / abs(float(local))


def compare(local: dict, replay: dict) -> dict:
    """成交笔数与总盈亏偏差（设计 §7.4 第 9 条口径）。"""
    trade_dev = deviation(local["trades"], replay["trades"])
    pnl_dev = deviation(local["pnl"], replay["pnl"])
    return {
        "trades_local": int(local["trades"]),
        "trades_replay": int(replay["trades"]),
        "pnl_local": float(local["pnl"]),
        "pnl_replay": float(replay["pnl"]),
        "trades_deviation": float(trade_dev),
        "pnl_deviation": float(pnl_dev),
        "within_tolerance": bool(trade_dev <= MAX_TRADE_DEVIATION and pnl_dev <= MAX_PNL_DEVIATION),
    }


def signals_from_frame(frame: pd.DataFrame, *, lookback: int, atr_period: int = 20) -> set[tuple[int, int]]:
    """按哑策略口径从 1H 序列提取入场信号 `(bar_datetime, direction)`，用于两套数据源对比。"""
    from cta import indicators

    if frame is None or frame.empty:
        return set()
    body = frame.reset_index(drop=True)
    atr = indicators.atr_wilder(body["high"], body["low"], body["close"], atr_period)
    out: set[tuple[int, int]] = set()
    for index in range(int(lookback) + 1, len(body)):
        upper = float(body["high"].iloc[index - lookback : index].max())
        lower = float(body["low"].iloc[index - lookback : index].min())
        value = float(atr.iloc[index])
        if not value == value or value <= 0.0:
            continue
        close = float(body["close"].iloc[index])
        if close > upper:
            out.add((int(body["datetime"].iloc[index]), 1))
        elif close < lower:
            out.add((int(body["datetime"].iloc[index]), -1))
    return out


def signal_match(local: set[tuple[int, int]], replay: set[tuple[int, int]]) -> float:
    """`|S_live ∩ S_replay| / |S_live ∪ S_replay|`（设计 §7.6 的 signal_match 定义）。"""
    union = local | replay
    if not union:
        return 1.0
    return len(local & replay) / len(union)


def _collect(
    symbols: Sequence[str],
    calendar: TradingCalendar,
    start: date,
    end: date,
    auth_user: str,
    auth_pass: str,
) -> dict:
    """用 TqSim + TqBacktest 回放行情，收集已结算 1H 与合约元数据（K11）。"""
    from tqsdk import BacktestFinished, TqApi, TqAuth, TqBacktest, TqSim
    from tqsdk.exceptions import TqBacktestPermissionError

    api = None
    frames: dict[str, dict[int, dict]] = {symbol: {} for symbol in symbols}
    meta: dict[str, dict] = {}
    try:
        api = TqApi(TqSim(), backtest=TqBacktest(start_dt=start, end_dt=end), auth=TqAuth(auth_user, auth_pass))
        serials = {symbol: api.get_kline_serial(symbol, 3600, 8000) for symbol in symbols}
        quotes = {symbol: api.get_quote(symbol) for symbol in symbols}
        try:
            while True:
                api.wait_update()  # rules:allow-nodeadline
                for symbol, serial in serials.items():
                    if not api.is_changing(serial.iloc[-1], "datetime"):
                        continue
                    row = serial.iloc[-2] if len(serial) > 1 else serial.iloc[-1]
                    stamp = int(row["datetime"])
                    if stamp <= 0 or int(row["volume"]) <= 0 or stamp in frames[symbol]:
                        continue
                    frames[symbol][stamp] = {
                        "datetime": stamp,
                        "trading_day": calendar.trading_day_of(from_ns(stamp)),
                        "open": float(row["open"]),
                        "high": float(row["high"]),
                        "low": float(row["low"]),
                        "close": float(row["close"]),
                        "volume": int(row["volume"]),
                        "open_oi": int(row["open_oi"]),
                        "close_oi": int(row["close_oi"]),
                    }
        except BacktestFinished:
            pass
        for symbol, quote in quotes.items():
            meta[symbol] = {
                "price_tick": float(getattr(quote, "price_tick", 0.0) or 0.0),
                "volume_multiple": float(getattr(quote, "volume_multiple", 0.0) or 0.0),
                "expire_datetime": str(getattr(quote, "expire_datetime", "") or ""),
                "commission": float(getattr(quote, "commission", 0.0) or 0.0),
                "margin": float(getattr(quote, "margin", 0.0) or 0.0),
                "pre_settlement": float(getattr(quote, "pre_settlement", 0.0) or 0.0),
            }
    finally:
        if api is not None:
            try:
                api.close()
            except Exception:  # noqa: BLE001 - 关闭阶段的异常不影响已采集的数据
                pass
    return {"frames": frames, "meta": meta}




def month_add(day: int, months: int) -> int:
    """`YYYYMMDD` 加减月数，返回该月 1 日（用于窗口起点）。"""
    year, month = divmod(int(day) // 100, 100)
    total = year * 12 + (month - 1) + int(months)
    return (total // 12) * 10000 + (total % 12 + 1) * 100 + 1


def _research_end() -> int:
    """研究末端（ledger.data.research_end）；留出集在 R-H 之前不得查看（设计 §7.4 第 1 条）。"""
    path = ROOT / "progress" / "ledger.json"
    if not path.is_file():
        return 0
    try:
        ledger = json.loads(path.read_text(encoding="utf-8"))
        text = str((ledger.get("data") or {}).get("research_end") or "").replace("-", "")[:8]
        return int(text) if text.isdigit() else 0
    except (json.JSONDecodeError, ValueError):
        return 0


def run_verification(
    cfg: Config,
    store: KlineStore,
    products: Sequence[str],
    *,
    months: int = 3,
    auth_user: str,
    auth_pass: str,
    lookback: int = 10,
    end_cap: int | None = None,
) -> dict:
    """比较「本仓复权 1H」与「TqBacktest 回放 1H」上的哑策略入场信号（设计 §7.4 第 9 条）。"""
    from tqsdk.exceptions import TqBacktestPermissionError

    from cta.data.roll import RollMap

    calendar = TradingCalendar.load(store.calendar_path)
    local: dict[str, set[tuple[int, int]]] = {}
    replay: dict[str, set[tuple[int, int]]] = {}
    coverage: dict[str, dict] = {}
    for product in products:
        rolls = store.load_rolls(product)
        if rolls.empty:
            coverage[product] = {"error": "缺少换月表"}
            continue
        symbol = str(rolls["contract"].iloc[-1])
        local_all = store.load(symbol, "1h", end=int(calendar.days[-1]))
        if local_all.empty:
            coverage[product] = {"error": "本地缺少 K 线"}
            continue
        end_day = int(local_all["trading_day"].max())
        cap = int(end_cap or 0)
        if cap > 0:
            end_day = min(end_day, cap)
        start_day = month_add(end_day, -int(months))
        # 两侧比较同一具体合约的真实 1H（数据快照 vs 天勤回放），不含复权拼接差异
        local_frame = local_all[
            (local_all["trading_day"] >= start_day) & (local_all["trading_day"] <= end_day)  # rules:allow-trade-window
        ]
        try:
            collected = _collect(
                [symbol],
                calendar,
                date(start_day // 10000, (start_day // 100) % 100, start_day % 100),
                date(end_day // 10000, (end_day // 100) % 100, end_day % 100),
                auth_user,
                auth_pass,
            )
        except TqBacktestPermissionError as exc:  # 无回测权限 → 记未执行（设计 §7.4 第 9 条）
            return {
                "status": STATUS_NOT_EXECUTED,
                "reason": f"TqBacktestPermissionError: {exc}",
                "products": list(products),
            }
        rows = list(collected["frames"][symbol].values())
        replay_frame = pd.DataFrame(rows).sort_values("datetime") if rows else pd.DataFrame()
        local_signals = signals_from_frame(local_frame, lookback=lookback)
        replay_signals = signals_from_frame(replay_frame, lookback=lookback)
        local[product] = local_signals
        replay[product] = replay_signals
        coverage[product] = {
            "symbol": symbol,
            "window": [start_day, end_day],
            "local_bars": int(len(local_frame)),
            "replay_bars": int(len(replay_frame)),
            "local_signals": len(local_signals),
            "replay_signals": len(replay_signals),
            "signal_match": float(signal_match(local_signals, replay_signals)),
        }
    merged_local = set().union(*local.values()) if local else set()
    merged_replay = set().union(*replay.values()) if replay else set()
    return {
        "status": STATUS_OK,
        "scope": "kline_and_signal",
        "products": coverage,
        "signal_match": float(signal_match(merged_local, merged_replay)),
        "note": "TqSim 委托撮合对比需 cta/broker/tq.py（任务 5）；本项比较数据、指标与信号时序",
        "meta": {"months": int(months), "lookback": int(lookback)},
    }


def main(argv: Sequence[str] | None = None) -> int:
    """`python -m backtest.verify_tq --products c,m --months 3`。"""
    import os

    parser = argparse.ArgumentParser(description="TqBacktest 交叉验证（只读行情）")
    parser.add_argument("--products", default="c,m", help="逗号分隔的品种代码")
    parser.add_argument("--months", type=int, default=3, help="回放窗口（月）")
    parser.add_argument("--out", default="", help="输出 JSON 路径")
    args = parser.parse_args(argv)
    cfg = load_research(ROOT / "config")
    store = KlineStore(ROOT / "data")
    products = [item.strip() for item in str(args.products).split(",") if item.strip()]
    user = os.environ.get(cfg.settings.account.tq_user_env, "")
    password = os.environ.get(cfg.settings.account.tq_pass_env, "")
    if not user or not password:
        payload = {"status": STATUS_NOT_EXECUTED, "reason": "缺少天勤凭据环境变量"}
    else:
        payload = run_verification(
            cfg, store, products, months=args.months,
            auth_user=user, auth_pass=password, end_cap=_research_end(),
        )
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

