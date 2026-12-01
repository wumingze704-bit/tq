"""蒙特卡洛：交易序列独立重抽样与平稳块自助重抽样，输出回撤分布（设计 §7.4 第 7 条）。

`r_i = pnl_i / 入场时权益`；按出场时间排序后：(a) 有放回独立重抽样 1,000 次；(b) 平稳块自助重抽样 1,000 次
（平均块长 10 笔）；以复利生成净值并取最大回撤。门槛（95 分位 ≤ 25%、回撤超过 25% 的概率 ≤ 5%）取两者中
更差者；随机种子写入 meta.json。本模块不使用 TqSdk。
"""

from __future__ import annotations

import math
from typing import Iterable, Mapping, Sequence

import numpy as np

#: 设计 §7.4 第 7 条：重抽样次数、平均块长与门槛。
DRAWS = 1000
AVG_BLOCK = 10
DD_THRESHOLD = 0.25
P95_LIMIT = 0.25
PROB_LIMIT = 0.05


def r_series(
    trades: Sequence[Mapping[str, object]],
    equity_daily: Sequence[Mapping[str, object]],
    *,
    initial_equity: float = 30000.0,
) -> list[float]:
    """`r_i = pnl_i / 入场时权益`，按出场时间排序（设计 §7.4 第 7 条）。"""
    by_day: dict[int, float] = {}
    for row in equity_daily:
        by_day[int(row["trading_day"])] = float(row["equity"])
    ordered = sorted(trades, key=lambda item: int(item.get("exit_time", 0)))
    out: list[float] = []
    for trade in ordered:
        day = int(trade.get("entry_trading_day", 0))
        equity = by_day.get(day, initial_equity)
        if equity <= 0:
            continue
        out.append(float(trade.get("pnl", 0.0)) / float(equity))
    return out


def drawdown_of(r_values: Iterable[float], *, initial: float = 1.0) -> float:
    """按复利生成净值并返回最大回撤。"""
    equity = float(initial)
    peak = equity
    worst = 0.0
    for value in r_values:
        equity *= 1.0 + float(value)
        peak = max(peak, equity)
        if peak > 0:
            worst = max(worst, 1.0 - equity / peak)
    return float(worst)


def independent_drawdowns(r_values: Sequence[float], *, draws: int = DRAWS, seed: int = 0) -> np.ndarray:
    """(a) 有放回独立重抽样：每次抽与样本等量的交易。"""
    values = np.asarray(list(r_values), dtype=float)
    if values.size == 0:
        return np.zeros(0, dtype=float)
    rng = np.random.default_rng(int(seed))
    out = np.empty(int(draws), dtype=float)
    for index in range(int(draws)):
        sample = rng.choice(values, size=values.size, replace=True)
        out[index] = drawdown_of(sample)
    return out


def block_lengths(total: int, *, average_block: int = AVG_BLOCK, rng: np.random.Generator) -> list[int]:
    """平稳块自助的块长序列：几何分布，均值 = `average_block`（设计 §7.4 第 7 条）。"""
    if total <= 0:
        return []
    probability = 1.0 / float(max(1, average_block))
    lengths: list[int] = []
    remaining = int(total)
    while remaining > 0:
        length = int(rng.geometric(probability))
        length = max(1, min(length, remaining))
        lengths.append(length)
        remaining -= length
    return lengths


def stationary_block_drawdowns(
    r_values: Sequence[float],
    *,
    draws: int = DRAWS,
    average_block: int = AVG_BLOCK,
    seed: int = 0,
) -> tuple[np.ndarray, list[int]]:
    """(b) 平稳块自助：随机起点取连续块，块长几何分布，拼接后计算回撤。"""
    values = np.asarray(list(r_values), dtype=float)
    if values.size == 0:
        return np.zeros(0, dtype=float), []
    rng = np.random.default_rng(int(seed))
    out = np.empty(int(draws), dtype=float)
    last_lengths: list[int] = []
    for index in range(int(draws)):
        lengths = block_lengths(values.size, average_block=average_block, rng=rng)
        pieces: list[np.ndarray] = []
        for length in lengths:
            start = int(rng.integers(0, values.size))
            idx = (start + np.arange(length)) % values.size
            pieces.append(values[idx])
        sample = np.concatenate(pieces) if pieces else values
        out[index] = drawdown_of(sample)
        last_lengths = lengths
    return out, last_lengths


def summarize(drawdowns: Sequence[float], *, threshold: float = DD_THRESHOLD) -> dict:
    """回撤分布摘要：均值、95 分位、最大值与超过门槛的概率。``"""
    array = np.asarray(list(drawdowns), dtype=float)
    if array.size == 0:
        return {"mean": None, "p95": None, "max": None, "prob_over": None, "draws": 0}
    return {
        "mean": float(array.mean()),
        "p95": float(np.percentile(array, 95)),
        "max": float(array.max()),
        "prob_over": float((array > float(threshold)).mean()),
        "draws": int(array.size),
    }


def evaluate(
    r_values: Sequence[float],
    *,
    draws: int = DRAWS,
    average_block: int = AVG_BLOCK,
    seed: int = 0,
    threshold: float = DD_THRESHOLD,
    p95_limit: float = P95_LIMIT,
    prob_limit: float = PROB_LIMIT,
) -> dict:
    """两种方法各跑 `draws` 次并取更差者作为判定值（设计 §7.4 第 7 条）。"""
    independent = independent_drawdowns(r_values, draws=draws, seed=seed)
    stationary, lengths = stationary_block_drawdowns(
        r_values, draws=draws, average_block=average_block, seed=seed + 1
    )
    summary_i = summarize(independent, threshold=threshold)
    summary_b = summarize(stationary, threshold=threshold)
    worse_p95 = max(
        [value for value in (summary_i["p95"], summary_b["p95"]) if value is not None] or [0.0]
    )
    worse_prob = max(
        [value for value in (summary_i["prob_over"], summary_b["prob_over"]) if value is not None] or [0.0]
    )
    passed = bool(worse_p95 <= float(p95_limit) and worse_prob <= float(prob_limit))
    return {
        "independent": summary_i,
        "stationary": summary_b,
        "decision": {
            "p95": float(worse_p95),
            "prob_over": float(worse_prob),
            "threshold": float(threshold),
            "passed": passed,
        },
        "average_block": int(average_block),
        "seed": int(seed),
        "last_block_lengths": lengths,
        "trades": len(list(r_values)),
    }


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(float(value))

