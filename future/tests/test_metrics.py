"""绩效指标手算样例与 metrics.json 结构（设计 §7.3）。"""

from __future__ import annotations

import math

import pytest

from backtest.metrics import (
    GROUP_DIMS,
    SUMMARY_KEYS,
    build_metrics,
    cagr,
    max_drawdown,
    sharpe,
)

TRADES = [
    {"product": "c", "strategy": "A", "pnl": 300.0, "commission": 10.0, "r_multiple": 1.5,
     "entry_trading_day": 20240102, "gap_over_1r": False},
    {"product": "c", "strategy": "A", "pnl": -100.0, "commission": 10.0, "r_multiple": -0.5,
     "entry_trading_day": 20240103, "gap_over_1r": True},
    {"product": "m", "strategy": "B", "pnl": 200.0, "commission": 12.0, "r_multiple": 1.0,
     "entry_trading_day": 20250106, "gap_over_1r": False},
]

EQUITY = [
    {"trading_day": 20240102, "nav": 1.00, "equity": 30000.0},
    {"trading_day": 20240103, "nav": 1.10, "equity": 33000.0},
    {"trading_day": 20240104, "nav": 1.00, "equity": 30000.0},
    {"trading_day": 20250106, "nav": 1.20, "equity": 36000.0},
]


def test_max_drawdown_and_duration() -> None:
    """最大回撤按净值峰值计算（规则页 C6）。"""
    dd, days = max_drawdown([1.0, 1.1, 1.0, 1.2, 0.9])
    assert dd == pytest.approx(1.0 - 0.9 / 1.2)
    assert days == 1
    assert max_drawdown([])[0] == 0.0


def test_cagr_compounds_by_trading_days() -> None:
    nav = [1.0] * 252 + [1.1]
    assert cagr(nav) == pytest.approx(1.1 ** (252 / (len(nav) - 1)) - 1.0)


def test_sharpe_annualises_sqrt_252() -> None:
    nav = [1.0, 1.01, 1.02, 1.015, 1.03]
    returns = [0.01, 1.02 / 1.01 - 1, 1.015 / 1.02 - 1, 1.03 / 1.015 - 1]
    mean = sum(returns) / len(returns)
    var = sum((value - mean) ** 2 for value in returns) / (len(returns) - 1)
    expected = mean / math.sqrt(var) * math.sqrt(252)
    assert sharpe(nav) == pytest.approx(expected)


def test_trade_statistics_hand_values() -> None:
    """PF、胜率、盈亏比、期望 R、成本占毛利与 metrics.json 结构（设计 §7.3）。"""
    from pathlib import Path

    from cta.config import load_research

    cfg = load_research(Path(__file__).resolve().parents[1] / "config")
    metrics = build_metrics(TRADES, EQUITY, cfg=cfg, stats={"entry_abandon": 4})
    summary = metrics["summary"]
    assert summary["pf"] == pytest.approx(500.0 / 100.0)
    assert summary["win_rate"] == pytest.approx(2 / 3)
    assert summary["payoff"] == pytest.approx(250.0 / 100.0)
    assert summary["exp_r"] == pytest.approx((1.5 - 0.5 + 1.0) / 3)
    assert summary["cost_ratio"] == pytest.approx(32.0 / 500.0)
    assert summary["gap_over_1r"] == 1
    assert summary["entry_abandon"] == 4
    assert summary["max_dd"] == pytest.approx(1.0 - 1.0 / 1.1)
    assert summary["calmar"] == pytest.approx(summary["cagr"] / summary["max_dd"])
    assert set(SUMMARY_KEYS).issubset(summary)
    assert set(metrics) == {"summary", "groups", "meta"}
    assert set(GROUP_DIMS).issubset(metrics["groups"])
    assert metrics["groups"]["strategy"]["A"]["trades"] == 2
    assert metrics["groups"]["product"]["m"]["trades"] == 1
    assert "2024" in metrics["groups"]["year"]
    assert "农产品" in metrics["groups"]["sector"]
    assert metrics["groups"]["sector"]["农产品"]["trades"] == 3  # c、c、m 同属农产品板块


def test_metrics_meta_has_fold_group_and_backtest_fields() -> None:
    """`groups` 含「折」，`meta` 含 flatten_events / scale_usage / is_trades_by_fold / penalty_folds（设计 §7.3）。"""
    stats = {
        "is_trades_by_fold": {"0": {"normal": 120}},
        "penalty_folds": 0,
        "scale_usage": {"A": {"normal": 3}},
        "flatten_events": [],
    }
    metrics = build_metrics(TRADES, EQUITY, stats=stats)
    assert "fold" in metrics["groups"]
    assert metrics["meta"]["is_trades_by_fold"] == {"0": {"normal": 120}}
    assert metrics["meta"]["penalty_folds"] == 0
    assert metrics["meta"]["scale_usage"] == {"A": {"normal": 3}}
    assert metrics["meta"]["flatten_events"] == []

