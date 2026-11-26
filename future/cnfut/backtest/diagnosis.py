"""R3 诊断：逐年 IC、多空腿信号检验、成交腿盈亏分解（纯诊断，不产生回测运行）。

口径（与 `future/plan/1-研究循环.txt` §四 R3、`docs/research/R3.md` §6 一致）：

* **远期标准化收益** ``z``：``forward_ret / (sigma60 * sqrt(H))``，与 `scripts/research_core.py`
  的 Rank IC 完全同一算法（因此这里的 IC 与 `metrics.json` 里的 `rank_ic_*` 可直接对照）。
* **逐年 IC**：同一日截面 Spearman 序列按自然年分组，再做 Newey-West t（滞后 = H）。
* **腿的远期收益**：多头候选集（``pct >= 1-long_q`` 且 ``tsm_sign > 0``）取 ``z`` 均值，
  空头候选集取 ``-z`` 均值；两者 > 0 都表示"该腿有方向性信息"。
* **成交腿分解**：按引擎口径重放 ``trades.csv``（买开/卖开建仓、卖平/买平按均价实现、
  加仓更新均价），把已实现盈亏与手续费归到多/空两条腿并按平仓年份归年；期末未平仓按最后收盘盯市。
  ``capital + 净额合计 + 未平仓盯市`` 必须等于引擎最后权益，否则口径不一致。

本模块只读数据与已有产物，不下单、不取数、不写回测目录。
"""

from __future__ import annotations

from typing import Dict, Mapping, Optional

import numpy as np
import pandas as pd

from .metrics import newey_west_t

LEGS = ("long", "short")


# ---------------------------------------------------------------- 远期收益与 IC
def forward_z(frame: pd.DataFrame, horizon: int, price_col: str = "P",
              sigma_col: str = "sigma60") -> pd.Series:
    """波动标准化的远期收益（按品种 shift(-H)）；返回与 ``frame`` 同索引的 Series。"""
    ordered = frame.sort_values(["product", "trade_date"])
    forward = ordered.groupby("product")[price_col].shift(-horizon) / ordered[price_col] - 1.0
    z = forward / (ordered[sigma_col] * np.sqrt(horizon))
    return z.reindex(frame.index)


def rank_ic_series(frame: pd.DataFrame, score_column: str, horizon: int,
                   min_names: int = 4) -> pd.Series:
    """逐交易日的截面 Rank IC 序列（有效品种 < ``min_names`` 的日期不计）。"""
    data = frame.dropna(subset=[score_column, "sigma60"]).copy()
    data["z"] = forward_z(data, horizon)
    values: Dict[pd.Timestamp, float] = {}
    for day, group in data.groupby("trade_date", sort=True):
        clean = group.dropna(subset=[score_column, "z"])
        if len(clean) >= min_names:
            values[pd.Timestamp(day)] = float(clean[score_column].corr(clean["z"], method="spearman"))
    return pd.Series(values, dtype="float64").dropna()


def yearly_stats(series: pd.Series, lag: int, digits: int = 4) -> pd.DataFrame:
    """把逐日序列按自然年汇总：天数、均值、Newey-West t。"""
    clean = series.dropna()
    years = [pd.Timestamp(i).year for i in clean.index]
    rows = []
    for year in sorted(set(years)):
        chunk = clean[[flag == year for flag in years]]
        rows.append({
            "year": int(year),
            "days": int(len(chunk)),
            "mean": round(float(chunk.mean()), digits),
            "nw_t": round(newey_west_t(chunk, lag), 2),
        })
    return pd.DataFrame(rows)


def _spearman(frame: pd.DataFrame, score_column: str, value_column: str,
              min_names: int) -> float:
    if len(frame) < min_names:
        return float("nan")
    return float(frame[score_column].corr(frame[value_column], method="spearman"))


# ---------------------------------------------------------------- 多空腿（信号层）
def leg_daily_stats(features: pd.DataFrame, score_column: str, horizon: int,
                    long_q: float = 0.30, short_q: float = 0.30, min_pool_size: int = 6,
                    min_names: int = 3, require_atr: bool = True) -> pd.DataFrame:
    """逐日：多头/空头候选集的远期收益均值与腿内 IC。

    候选集定义与 `scripts/research_core.py::build_targets` 完全一致：
    在同一天、有效品种数 ≥ ``min_pool_size`` 的截面上，
    多头 = ``pct >= 1-long_q`` 且 ``tsm_sign > 0``，空头 = ``pct <= short_q`` 且 ``tsm_sign < 0``。
    """
    subset = [score_column, "sigma60", "tsm_sign", "product", "trade_date"]
    if require_atr and "atr_pts" in features.columns:
        subset.append("atr_pts")
    frame = features.dropna(subset=subset).copy()
    frame["z"] = forward_z(frame, horizon)
    frame["pct"] = frame.groupby("trade_date")[score_column].rank(pct=True)

    rows = []
    for day, group in frame.groupby("trade_date", sort=True):
        clean = group.dropna(subset=["z"])
        if len(clean) < min_pool_size:
            continue
        longs = clean[(clean["pct"] >= 1.0 - long_q) & (clean["tsm_sign"] > 0)]
        shorts = clean[(clean["pct"] <= short_q) & (clean["tsm_sign"] < 0)]
        rows.append({
            "trade_date": pd.Timestamp(day),
            "pool": int(len(clean)),
            "long_n": int(len(longs)),
            "long_z": float(longs["z"].mean()) if len(longs) else float("nan"),
            "long_ic": _spearman(longs, score_column, "z", min_names),
            "short_n": int(len(shorts)),
            "short_neg_z": float(-shorts["z"].mean()) if len(shorts) else float("nan"),
            "short_ic": _spearman(shorts, score_column, "z", min_names),
        })
    if not rows:
        return pd.DataFrame(columns=["pool", "long_n", "long_z", "long_ic",
                                     "short_n", "short_neg_z", "short_ic"])
    return pd.DataFrame(rows).set_index("trade_date")


def summarize_legs(daily: pd.DataFrame, lag: int) -> pd.DataFrame:
    """把 `leg_daily_stats` 的逐日结果按年（及 all）汇总成腿检验表。"""
    rows = []
    for leg, z_col, ic_col, n_col in (("long", "long_z", "long_ic", "long_n"),
                                      ("short", "short_neg_z", "short_ic", "short_n")):
        blocks = [("all", daily)]
        blocks.extend((str(int(year)), chunk) for year, chunk in daily.groupby(daily.index.year))
        for label, block in blocks:
            usable = block.dropna(subset=[z_col])
            rows.append({
                "leg": leg,
                "period": label,
                "days": int(len(usable)),
                "avg_names": round(float(block[n_col].mean()), 2) if len(block) else float("nan"),
                "mean_z": round(float(usable[z_col].mean()), 4) if len(usable) else float("nan"),
                "nw_t_z": round(newey_west_t(usable[z_col], lag), 2) if len(usable) else float("nan"),
                "mean_ic": round(float(usable[ic_col].mean()), 4) if len(usable) else float("nan"),
                "nw_t_ic": round(newey_west_t(usable[ic_col], lag), 2) if len(usable) else float("nan"),
            })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- 成交腿（实际盈亏）
def decompose_trades(trades: pd.DataFrame, multipliers: Mapping[str, float],
                     last_close: Mapping[str, float], capital: float,
                     engine_final_equity: Optional[float] = None) -> dict:
    """按引擎口径重放成交，把已实现盈亏/手续费拆到多空腿与年份。

    ``trades`` 需含 ``trade_date, symbol, side, lots, price, fee, status``；
    ``side`` 只能是 ``买开/卖开/卖平/买平``。``last_close`` 用于期末未平仓盯市。
    返回 ``{"legs": ..., "reconcile": ..., "skipped": ..., "anomalies": ...}``。
    """
    required = {"trade_date", "symbol", "side", "lots", "price", "fee", "status"}
    missing = required - set(trades.columns)
    if missing:
        raise ValueError(f"trades 缺少列: {sorted(missing)}")

    legs = {leg: {"gross": 0.0, "fees": 0.0, "closed": 0, "wins": 0,
                  "gross_by_year": {}, "fees_by_year": {},
                  "open_lots": 0, "open_mtm": 0.0}
            for leg in LEGS}
    state: Dict[str, dict] = {}
    anomalies = []
    skipped = {"blocked": 0, "unknown_side": 0, "no_multiple": 0, "no_position": 0}

    ordered = trades.copy()
    ordered["trade_date"] = pd.to_datetime(ordered["trade_date"])
    ordered = ordered.sort_values("trade_date", kind="stable")

    for row in ordered.itertuples():
        if str(row.status) != "成交" or not np.isfinite(float(row.price)):
            skipped["blocked"] += 1
            continue
        side = str(row.side)
        if side not in ("买开", "卖开", "卖平", "买平"):
            skipped["unknown_side"] += 1
            anomalies.append(f"{row.trade_date:%Y-%m-%d} {row.symbol} 未知方向 {side}")
            continue
        mult = float(multipliers.get(row.symbol, np.nan))
        if not np.isfinite(mult) or mult <= 0:
            skipped["no_multiple"] += 1
            anomalies.append(f"{row.trade_date:%Y-%m-%d} {row.symbol} 缺乘数")
            continue

        qty = abs(int(round(float(row.lots))))
        price = float(row.price)
        fee = float(row.fee) if np.isfinite(float(row.fee)) else 0.0
        year = int(row.trade_date.year)
        pos = state.get(row.symbol)

        if side in ("买开", "卖开"):
            leg = "long" if side == "买开" else "short"
            legs[leg]["fees"] += fee
            legs[leg]["fees_by_year"][year] = legs[leg]["fees_by_year"].get(year, 0.0) + fee
            signed = qty if side == "买开" else -qty
            if pos is None:
                state[row.symbol] = {"lots": signed, "entry": price, "mult": mult}
            elif (pos["lots"] > 0) == (signed > 0):
                total = abs(pos["lots"]) + qty
                pos["entry"] = (pos["entry"] * abs(pos["lots"]) + price * qty) / total
                pos["lots"] = pos["lots"] + signed
            else:
                # 引擎反手是"先平后开"两笔，出现这种组合说明成交记录不自洽
                skipped["no_position"] += 1
                anomalies.append(f"{row.trade_date:%Y-%m-%d} {row.symbol} 反向开仓（应拆成平+开）")
            continue

        leg = "long" if side == "卖平" else "short"
        legs[leg]["fees"] += fee
        legs[leg]["fees_by_year"][year] = legs[leg]["fees_by_year"].get(year, 0.0) + fee
        if pos is None or (pos["lots"] > 0) != (leg == "long"):
            skipped["no_position"] += 1
            anomalies.append(f"{row.trade_date:%Y-%m-%d} {row.symbol} {side} 找不到对应持仓")
            continue
        gross = (price - pos["entry"]) * mult * qty * (1.0 if leg == "long" else -1.0)
        legs[leg]["gross"] += gross
        legs[leg]["closed"] += 1
        legs[leg]["wins"] += int(gross > 0)
        legs[leg]["gross_by_year"][year] = legs[leg]["gross_by_year"].get(year, 0.0) + gross
        pos["lots"] += -qty if leg == "long" else qty
        if pos["lots"] == 0:
            del state[row.symbol]

    final_year = int(ordered["trade_date"].max().year) if len(ordered) else 0
    for symbol, pos in state.items():
        close = float(last_close.get(symbol, np.nan))
        if not np.isfinite(close):
            anomalies.append(f"{symbol} 未平仓但无最后收盘价，按开仓价盯市")
            close = pos["entry"]
        leg = "long" if pos["lots"] > 0 else "short"
        legs[leg]["open_lots"] += abs(int(pos["lots"]))
        legs[leg]["open_mtm"] += (close - pos["entry"]) * pos["mult"] * pos["lots"]

    for leg in LEGS:
        item = legs[leg]
        item["gross"] = round(item["gross"], 2)
        item["fees"] = round(item["fees"], 2)
        item["net"] = round(item["gross"] - item["fees"], 2)
        item["win_rate"] = round(item["wins"] / item["closed"], 3) if item["closed"] else None
        item["net_by_year"] = {year: round(item["gross_by_year"].get(year, 0.0)
                                           - item["fees_by_year"].get(year, 0.0), 2)
                               for year in sorted(set(item["gross_by_year"])
                                                  | set(item["fees_by_year"]))}
        item["open_mtm"] = round(item["open_mtm"], 2)

    total_net = sum(legs[leg]["net"] for leg in LEGS)
    open_mtm = sum(legs[leg]["open_mtm"] for leg in LEGS)
    computed = capital + total_net + open_mtm
    reconcile = {
        "capital": capital,
        "total_net": round(total_net, 2),
        "open_mtm": round(open_mtm, 2),
        "computed_equity": round(computed, 2),
        "engine_equity": None if engine_final_equity is None else round(float(engine_final_equity), 2),
        "diff": None if engine_final_equity is None else round(computed - float(engine_final_equity), 2),
        "ok": None if engine_final_equity is None else bool(abs(computed - float(engine_final_equity)) < 0.01),
    }
    return {"legs": legs, "reconcile": reconcile, "skipped": skipped, "anomalies": anomalies}


def last_close_by_symbol(bars: pd.DataFrame) -> Dict[str, float]:
    """每个合约最后一个有效收盘价（用于期末盯市）。"""
    frame = bars.dropna(subset=["close"])
    frame = frame[frame["close"] > 0]
    last = frame.sort_values("trade_date").groupby("symbol")["close"].last()
    return {str(symbol): float(value) for symbol, value in last.items()}


def multipliers_by_symbol(bars: pd.DataFrame) -> Dict[str, float]:
    """每个合约的合约乘数（品种静态属性，取该合约最后一行的值）。"""
    frame = bars.dropna(subset=["volume_multiple"])
    last = frame.sort_values("trade_date").groupby("symbol")["volume_multiple"].last()
    return {str(symbol): float(value) for symbol, value in last.items()}


def contribution(legs: Mapping[str, dict]) -> Dict[str, dict]:
    """把每腿净额折成占比（相对两腿绝对值之和，避免分母为 0）。"""
    nets = {leg: float(legs[leg]["net"]) for leg in LEGS}
    scale = sum(abs(value) for value in nets.values())
    return {leg: {"net": round(nets[leg], 2),
                  "share": round(nets[leg] / scale, 3) if scale > 0 else None}
            for leg in LEGS}


