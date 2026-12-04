"""成本模型：`[broker]` 计费规则、三种情景、平今、保证金与来源标注（设计 §7.2；规则页 Q8）。

第二代口径：单边 = max(交易所标准比率, fee_ratio) × 成交额；平今 × close_today_mult；
保证金率 = 交易所保证金率 + margin_add + 情景 margin_add_stress；品种覆盖节非 nan 优先。
"""

from __future__ import annotations

import math

import pytest

from backtest.costs import (
    SOURCE_BROKER,
    SOURCE_BROKER_NO_EXCHANGE,
    SOURCE_CONFIG,
    SOURCE_QUOTE_COMMISSION,
    CostModel,
    objective,
    penalty_trades,
)
from cta.config import BrokerCfg, CostDefaultsCfg, CostProductCfg, CostScenarioCfg, CostsConfig

NAN = float("nan")


def make_costs(
    *,
    fee_ratio: float = 0.0001,
    close_today_mult: float = 3.0,
    margin_add: float = 0.01,
    fee_markup: float = 1.0,
    products: dict | None = None,
) -> CostsConfig:
    """构造只依赖内存的 costs 配置（不含任何 config/ 文件）。"""
    broker = BrokerCfg(
        name="test",
        fee_ratio=fee_ratio,
        fee_floor="exchange",
        close_today_mult=close_today_mult,
        margin_add=margin_add,
        confirmed="test",
    )
    defaults = CostDefaultsCfg(
        slip_entry_ticks=1,
        slip_exit_ticks=1,
        slip_stop_ticks=2,
        slip_session_open_extra=1,
        fee_markup=fee_markup,
    )
    scenarios = {
        "base": CostScenarioCfg("base", 1.0, 1.0, 0.0),
        "stress": CostScenarioCfg("stress", 2.0, 1.5, 0.01),
        "extreme": CostScenarioCfg("extreme", 3.0, 2.0, 0.02),
    }
    return CostsConfig(broker=broker, default=defaults, scenarios=scenarios, products=products or {})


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
    for scenario, multiple in (("base", 1.0), ("stress", 1.5), ("extreme", 2.0)):
        model = CostModel(cfg, scenario, CONTRACTS)
        fee = model.commission("c", 3000.0, 10.0, "OPEN", symbol="DCE.c2701").commission
        assert fee == pytest.approx(3.0 * multiple)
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



def test_exchange_standard_floor_picks_higher() -> None:
    """单边费率 = max(交易所标准比率, fee_ratio)（设计 §7.2）。"""
    model = CostModel(make_costs(), "base", CONTRACTS)
    # c：交易所 1.1/(3000×10)=0.0000367 < 0.0001 → 取 fee_ratio
    assert model.commission("c", 3000.0, 10.0, "OPEN", symbol="DCE.c2701").commission == pytest.approx(3.0)
    # TA：交易所 3.0/(4800×5)=0.000125 > 0.0001 → 取交易所
    assert model.commission("TA", 6000.0, 5.0, "OPEN", symbol="CZCE.TA701").commission == pytest.approx(
        0.000125 * 6000.0 * 5.0
    )


def test_product_override_fee_wins() -> None:
    """品种覆盖节非 nan 的值优先于 `[broker]` 规则（设计 §7.2）。"""
    products = {"c": CostProductCfg("c", open_fee=2.0, close_fee=1.5, close_today_fee=4.0, broker_margin_rate=NAN)}
    model = CostModel(make_costs(products=products), "base", CONTRACTS)
    assert model.commission("c", 3000.0, 10.0, "OPEN", symbol="DCE.c2701").commission == pytest.approx(2.0)
    assert model.commission("c", 3000.0, 10.0, "CLOSE", symbol="DCE.c2701").commission == pytest.approx(1.5)
    breakdown = model.commission("c", 3000.0, 10.0, "CLOSE", symbol="DCE.c2701", is_close_today=True)
    assert breakdown.commission == pytest.approx(4.0) and breakdown.fee_source == SOURCE_CONFIG


def test_close_today_multiplies_open_fee() -> None:
    """平今单边 = close_today_mult × 开仓单边（设计 §7.2），按交易日判定由调用方传入。"""
    model = CostModel(make_costs(), "base", CONTRACTS)
    open_fee = model.commission("c", 3000.0, 10.0, "OPEN", symbol="DCE.c2701").commission
    close_fee = model.commission("c", 3000.0, 10.0, "CLOSE", symbol="DCE.c2701").commission
    close_today = model.commission(
        "c", 3000.0, 10.0, "CLOSE", symbol="DCE.c2701", is_close_today=True
    ).commission
    assert close_fee == pytest.approx(open_fee)
    assert close_today == pytest.approx(3.0 * open_fee)


def test_roundtrip_fee_takes_worst_case() -> None:
    """设计 §7.2：`open + max(close, close_today)`，取最坏。"""
    model = CostModel(make_costs(), "base", CONTRACTS)
    open_fee = model.commission("c", 3000.0, 10.0, "OPEN", symbol="DCE.c2701").commission
    close_today = model.commission(
        "c", 3000.0, 10.0, "CLOSE", symbol="DCE.c2701", is_close_today=True
    ).commission
    assert model.roundtrip_fee("c", 3000.0, 10.0, symbol="DCE.c2701") == pytest.approx(open_fee + close_today)


def test_fee_fallback_marks_quote_commission() -> None:
    """快照缺少 pre_settlement 时按快照 commission 反算，并标注 `quote_commission`（设计 §7.2）。"""
    contracts = {"DCE.c2701": {"volume_multiple": 10.0, "commission": 1.1}}
    model = CostModel(make_costs(), "base", contracts)
    breakdown = model.commission("c", 3000.0, 10.0, "OPEN", symbol="DCE.c2701")
    assert breakdown.commission == pytest.approx(1.1)
    assert breakdown.fee_source == SOURCE_QUOTE_COMMISSION


def test_broker_rule_without_snapshot() -> None:
    """无快照时按 fee_ratio 计费并标注 `broker_rule_no_exchange`（不得报错）。"""
    model = CostModel(make_costs(), "base", {})
    breakdown = model.commission("c", 3000.0, 10.0, "OPEN", symbol="DCE.c2701")
    assert breakdown.commission == pytest.approx(3.0)
    assert breakdown.fee_source == SOURCE_BROKER_NO_EXCHANGE
    assert model.fee_source == SOURCE_BROKER_NO_EXCHANGE


def test_margin_rate_uses_exchange_plus_add_and_stress() -> None:
    """保证金率 = margin/(前结算×乘数) + margin_add + 情景 stress（设计 §7.2）。"""
    base = CostModel(make_costs(), "base", CONTRACTS)
    assert base.margin_rate("c", symbol="DCE.c2701") == pytest.approx(2100.0 / (3000.0 * 10.0) + 0.01)
    assert base.margin_source == SOURCE_BROKER
    stress = CostModel(make_costs(), "stress", CONTRACTS)
    assert stress.margin_rate("c", symbol="DCE.c2701") == pytest.approx(
        2100.0 / (3000.0 * 10.0) + 0.01 + 0.01
    )


def test_margin_rate_product_override_wins() -> None:
    products = {"c": CostProductCfg("c", NAN, NAN, NAN, broker_margin_rate=0.12)}
    model = CostModel(make_costs(products=products), "base", CONTRACTS)
    assert model.margin_rate("c", symbol="DCE.c2701") == pytest.approx(0.12)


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
    assert math.isnan(objective(float("nan"), 0.0, 10))


def test_expired_contract_falls_back_to_current_main_snapshot() -> None:
    """D-25 回归：历史合约快照缺 commission/margin 时回退到该品种当前上市合约（设计 §7.2）。"""
    contracts = {
        "DCE.c2205": {
            "price_tick": 1.0,
            "volume_multiple": 10.0,
            "commission": None,
            "margin": None,
            "pre_settlement": 2908.0,
            "expired": True,
            "expire_datetime": 1652857200.0,
        },
        "DCE.c2609": {
            "price_tick": 1.0,
            "volume_multiple": 10.0,
            "commission": 1.1,
            "margin": 2100.0,
            "pre_settlement": 3000.0,
            "expired": False,
            "expire_datetime": 1790000000.0,
        },
    }
    model = CostModel(make_costs(), "base", contracts)
    fee = model.commission("c", 2908.0, 10.0, "OPEN", symbol="DCE.c2205").commission
    assert fee == pytest.approx(max(1.1 / (3000.0 * 10.0), 0.0001) * 2908.0 * 10.0)
    rate = model.margin_rate("c", symbol="DCE.c2205", pre_settlement=2908.0, multiplier=10.0)
    assert rate == pytest.approx(2100.0 / (2908.0 * 10.0) + 0.01)
    assert model.fee_source in {SOURCE_BROKER, SOURCE_QUOTE_COMMISSION}

