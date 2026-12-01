"""蒙特卡洛：固定种子可复现、块长分布、取更差者（设计 §7.4 第 7 条）。"""

from __future__ import annotations

import numpy as np
import pytest

from backtest.montecarlo import (
    block_lengths,
    drawdown_of,
    evaluate,
    independent_drawdowns,
    r_series,
    stationary_block_drawdowns,
    summarize,
)

TRADES = [
    {"pnl": 300.0, "entry_trading_day": 20240102, "exit_time": 1},
    {"pnl": -150.0, "entry_trading_day": 20240103, "exit_time": 2},
    {"pnl": 120.0, "entry_trading_day": 20240104, "exit_time": 3},
    {"pnl": -80.0, "entry_trading_day": 20240105, "exit_time": 4},
    {"pnl": 220.0, "entry_trading_day": 20240108, "exit_time": 5},
]
EQUITY = [{"trading_day": 20240102 + index, "equity": 30000.0} for index in range(10)]


def test_r_series_uses_entry_equity() -> None:
    """`r_i = pnl_i / 入场时权益`（设计 §7.4 第 7 条）。"""
    values = r_series(TRADES, EQUITY, initial_equity=30000.0)
    assert len(values) == len(TRADES)
    assert values[0] == pytest.approx(300.0 / 30000.0)


def test_drawdown_of_compounds() -> None:
    assert drawdown_of([0.1, -0.5]) == pytest.approx(1.0 - 1.1 * 0.5 / 1.1)
    assert drawdown_of([]) == 0.0


def test_fixed_seed_reproducible() -> None:
    """固定种子结果可复现。"""
    values = [0.01, -0.02, 0.03, -0.01, 0.005]
    first = independent_drawdowns(values, draws=50, seed=7)
    second = independent_drawdowns(values, draws=50, seed=7)
    assert np.array_equal(first, second)
    blocks_a, lengths_a = stationary_block_drawdowns(values, draws=20, seed=11)
    blocks_b, lengths_b = stationary_block_drawdowns(values, draws=20, seed=11)
    assert np.array_equal(blocks_a, blocks_b)
    assert lengths_a == lengths_b


def test_block_length_distribution_mean() -> None:
    """平稳块自助力求平均块长 = 10 笔。"""
    rng = np.random.default_rng(3)
    lengths: list[int] = []
    for _ in range(400):
        lengths.extend(block_lengths(200, average_block=10, rng=rng))
    assert 8.0 <= float(np.mean(lengths)) <= 12.0
    assert min(lengths) >= 1


def test_worse_of_two_methods_decides() -> None:
    """判定值取两种方法中更差者（95 分位与超门槛概率分别取最大）。"""
    rng = np.random.default_rng(5)
    values = list(rng.normal(0.002, 0.02, size=200))
    outcome = evaluate(values, draws=200, seed=1)
    expected_p95 = max(outcome["independent"]["p95"], outcome["stationary"]["p95"])
    expected_prob = max(outcome["independent"]["prob_over"], outcome["stationary"]["prob_over"])
    assert outcome["decision"]["p95"] == pytest.approx(expected_p95)
    assert outcome["decision"]["prob_over"] == pytest.approx(expected_prob)
    assert outcome["decision"]["passed"] == (
        expected_p95 <= 0.25 and expected_prob <= 0.05
    )
    assert outcome["seed"] == 1
    assert outcome["average_block"] == 10


def test_summarize_empty_is_none() -> None:
    summary = summarize([])
    assert summary["p95"] is None and summary["draws"] == 0
