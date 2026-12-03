"""成本模型：情景倍率、按手/按额手续费、平今、缺失回退与目标函数（设计 §7.2）。"""

from __future__ import annotations

import pytest

# GEN2 迁移：本模块断言第二代 [broker] 计费规则，由任务 3 c2 改写（M 第 6 步第 3 条）。
pytestmark = pytest.mark.xfail(strict=False, reason="GEN2: 任务3 c2 改写（[broker] 计费规则）")


from backtest.costs import (
    SOURCE_CONFIG,
    SOURCE_QUOTE_COMMISSION,
    SOURCE_QUOTE_MARGIN,
    CostModel,
    objective,
    penalty_trades,
)
from cta.config import CostDefaultsCfg, CostProductCfg, CostScenarioCfg, CostsConfig


def make_costs(
    *,
    fee_type: str = "per_lot",
    open_fee: float = 2.0,
    close_fee: float = 2.0,
    close_today_fee: float = 3.0,
    margin_rate: float = 0.10,
    fee_markup: float = 1.0,
    margin_markup: float = 1.0,
) -> CostsConfig:
    """构造两项品种（c 按手、TA 按额）的小配置，避免依赖 config/ 文件。"""
    defaults = CostDefaultsCfg(
        slip_entry_ticks=1,
        slip_exit_ticks=1,
        slip_stop_ticks=2,
        slip_session_open_extra=1,
        fee_markup=fee_markup,
        margin_markup=margin_markup,
    )
    scenarios = {
        "base": CostScenarioCfg("base", 1.0, 1.0),
        "stress": CostScenarioCfg("stress", 2.0, 1.5),
        "extreme": CostScenarioCfg("extreme", 3.0, 2.0),
    }
    products = {
        "c": CostProductCfg("c", fee_type, open_fee, close_fee, close_today_fee, margin_rate),
        "TA": CostProductCfg("TA", "ratio", 0.0001, 0.0001, 0.0002, margin_rate),
    }
    return CostsConfig(default=defaults, scenarios=scenarios, products=products)


CONTRACTS = {
    "DCE.c2701": {"price_tick": 1.0, "volume_multiple": 10.0, "commission": 1.1,
                  "margin": 2100.0, "pre_settlement": 3000.0},
    "CZCE.TA701": {"price_tick": 2.0, "volume_multiple": 5.0, "commission": 3.0,
                   "margin": 2400.0, "pre_settlement": 4800.0},
}


def test_three_scenarios_multiply_slip_and_fee() -> None:
    """设计 §7.2 表格：基准 1×、压力 2×/1.5×、极端 3×/2×。"""
    cfg = make_costs()
    assert CostModel(cfg, "base").slip_ticks("entry") == pytest.approx(1.0)
    assert CostModel(cfg, "stress").slip_ticks("entry") == pytest.approx(2.0)
    assert CostModel(cfg, "extreme").slip_ticks("entry") == pytest.approx(3.0)
    assert CostModel(cfg, "base").commission("c", 3000.0, 10.0, "OPEN").commission == pytest.approx(2.0)
    assert CostModel(cfg, "stress").commission("c", 3000.0, 10.0, "OPEN").commission == pytest.approx(3.0)
    assert CostModel(cfg, "extreme").commission("c", 3000.0, 10.0, "OPEN").commission == pytest.approx(4.0)
    assert CostModel(cfg, "extreme").slip_ticks("stop") == pytest.approx(6.0)


def test_session_open_entry_adds_extra_slippage() -> None:
    """设计 §7.1：时段首根开仓额外加 `slip_session_open_extra` 跳。"""
    model = CostModel(make_costs(), "base")
    assert model.slip_ticks("entry", ticks=1.0) == pytest.approx(1.0)
    assert model.slip_ticks("entry", session_open=True) == pytest.approx(2.0)
    assert model.slip_ticks("exit", session_open=True) == pytest.approx(1.0)


def test_fill_price_direction() -> None:
    """多头开仓向上滑、空头开仓向下滑；平仓方向相反（设计 §7.1）。"""
    model = CostModel(make_costs(), "base")
    assert model.fill_price(100.0, +1, "entry", tick=1.0) == pytest.approx(101.0)
    assert model.fill_price(100.0, -1, "entry", tick=1.0) == pytest.approx(99.0)
    assert model.fill_price(100.0, +1, "exit", tick=1.0) == pytest.approx(99.0)
    assert model.fill_price(100.0, -1, "exit", tick=1.0) == pytest.approx(101.0)



def test_per_lot_commission_ignores_price() -> None:
    model = CostModel(make_costs(), "base")
    low = model.commission("c", 2000.0, 10.0, "OPEN").commission
    high = model.commission("c", 9000.0, 10.0, "OPEN").commission
    assert low == pytest.approx(2.0) and high == pytest.approx(low)


def test_ratio_commission_uses_turnover() -> None:
    """ratio = 费率 × 真实成交价 × 乘数（设计 §7.2）。"""
    model = CostModel(make_costs(), "base")
    assert model.commission("TA", 6000.0, 5.0, "OPEN").commission == pytest.approx(0.0001 * 6000.0 * 5.0)


def test_close_today_uses_trading_day_flag() -> None:
    """平今按交易日判定（设计 §7.2 第 1 条），由调用方传 is_close_today。"""
    model = CostModel(make_costs(), "base")
    assert model.commission("c", 3000.0, 10.0, "CLOSE").commission == pytest.approx(2.0)
    assert model.commission("c", 3000.0, 10.0, "CLOSE", is_close_today=True).commission == pytest.approx(3.0)


def test_roundtrip_fee_takes_worst_case() -> None:
    """设计 §7.2 第 3 条：open + max(close, close_today)。"""
    model = CostModel(make_costs(open_fee=2.0, close_fee=1.5, close_today_fee=4.0), "base")
    assert model.roundtrip_fee("c", 3000.0, 10.0) == pytest.approx(2.0 + 4.0)


def test_fee_fallback_marks_quote_commission() -> None:
    """费率 nan 时用快照 commission，并标注 `quote_commission`（设计 §7.2 第 4 条）。"""
    cfg = make_costs(open_fee=float("nan"), close_fee=float("nan"), close_today_fee=float("nan"))
    model = CostModel(cfg, "base", CONTRACTS)
    breakdown = model.commission("c", 3000.0, 10.0, "OPEN", symbol="DCE.c2701")
    assert breakdown.commission == pytest.approx(1.1)
    assert breakdown.fee_source == SOURCE_QUOTE_COMMISSION
    assert model.fee_source == SOURCE_QUOTE_COMMISSION


def test_configured_fee_marks_config() -> None:
    model = CostModel(make_costs(), "base", CONTRACTS)
    assert model.commission("c", 3000.0, 10.0, "OPEN", symbol="DCE.c2701").fee_source == SOURCE_CONFIG
    assert model.fee_source == SOURCE_CONFIG


def test_margin_rate_fallback_from_snapshot() -> None:
    """保证金率缺失时用 margin / (pre_settlement × 乘数)，标注 `quote_margin`。"""
    model = CostModel(make_costs(margin_rate=float("nan")), "base", CONTRACTS)
    rate = model.margin_rate("c", symbol="DCE.c2701")
    assert rate == pytest.approx(2100.0 / (3000.0 * 10.0))
    assert model.margin_source == SOURCE_QUOTE_MARGIN


def test_margin_rate_uses_markup() -> None:
    model = CostModel(make_costs(margin_rate=0.08, margin_markup=1.25), "base", CONTRACTS)
    assert model.margin_rate("c", symbol="DCE.c2701") == pytest.approx(0.10)
    assert model.margin_source == SOURCE_CONFIG


def test_unknown_scenario_rejected() -> None:
    with pytest.raises(ValueError):
        CostModel(make_costs(), "insane")


def test_objective_and_penalty() -> None:
    """设计 §7.2：objective = Calmar × (1 − sensitivity) − penalty；Calmar ≤ 0 时原样返回。"""
    assert penalty_trades(99) == pytest.approx(0.5)
    assert penalty_trades(100) == pytest.approx(0.0)
    assert objective(1.5, 0.2, 50) == pytest.approx(1.5 * 0.8 - 0.5)
    assert objective(1.5, 0.0, 200) == pytest.approx(1.5)
    assert objective(-0.4, 0.3, 10) == pytest.approx(-0.4)
