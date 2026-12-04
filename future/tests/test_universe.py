"""动态交易池（第二代）：10 条入池规则、E_ref 比例安全线、滞回、相关对、保证金来源与回退。

设计 §4.1–§4.4。
"""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest

from cta.config import CostProductCfg, CostsConfig, load_research
from cta.universe import (
    ACTIVE,
    EXCLUDED,
    MARGIN_CONFIG,
    MARGIN_QUOTE,
    MARGIN_SCENARIO,
    WATCH,
    BacktestMarginSource,
    DailySnapshot,
    MarginEstimate,
    MarginSource,
    QuoteMarginSource,
    ScenarioMarginSource,
    UniverseFilter,
    check_group_limits,
    correlation_pairs,
    evaluate_snapshot,
    is_limit_locked,
    next_lock_exclude_days,
)

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")

E_REF = 30000.0          # L = 5001，R_max = 600，入池风险可行线 = 552


def make_costs(rate: float = 0.12) -> CostsConfig:
    """构造只覆盖 FG 保证金率的成本对象（其余沿用项目配置）。"""
    return replace(
        CFG.costs,
        products={"FG": CostProductCfg("FG", 2.0, 2.0, 2.0, rate)},
    )


class FixedMarginSource(MarginSource):
    """测试替身：固定单手保证金。"""

    def __init__(self, value: float) -> None:
        self.value = float(value)

    def estimate(self, product: str, price: float, multiplier: float) -> MarginEstimate:
        return MarginEstimate(self.value, MARGIN_CONFIG)


def snapshot(**overrides) -> DailySnapshot:
    base = dict(
        product="FG",
        main_contract="CZCE.FG509",
        expire_day=20270315,
        daily_volumes=(200000.0,) * 20,
        last_close_oi=150000.0,
        atr_1h=6.0,
        price_tick=1.0,
        multiplier=20.0,
        roundtrip_fee=20.0,
        price=1400.0,
        exchange="CZCE",
        warmed=True,
    )
    base.update(overrides)
    return DailySnapshot(**base)


def evaluate(margin_rate: float = 0.12, *, equity_ref: float = E_REF, **overrides):
    return evaluate_snapshot(
        snapshot(**overrides), CFG, BacktestMarginSource(make_costs(margin_rate)), 20261201,
        equity_ref=equity_ref,
    )


def test_all_rules_pass_is_active() -> None:
    decision = evaluate()
    assert decision.status == ACTIVE and decision.tradable
    for key in ("1_expiry", "2_margin", "3_liquidity", "4_feasibility", "5_granularity",
                "6_limit_lock", "7_data", "8_min_volume", "9_permission", "10_warmup"):
        assert decision.rules[key] == "pass", key
    assert decision.margin_source == MARGIN_CONFIG
    # 1400 × 20 × 0.12 = 3360 ≤ L = 5001
    assert decision.margin_est == pytest.approx(3360.0)
    assert decision.equity_ref == pytest.approx(E_REF)


def test_rule1_expiry_excludes() -> None:
    assert evaluate(expire_day=20261220).status == EXCLUDED
    assert evaluate(expire_day=None).status == EXCLUDED
    assert evaluate(main_contract=None).status == EXCLUDED


def test_rule2_proportional_safety_line_excludes() -> None:
    decision = evaluate(margin_rate=0.25)  # 1400 × 20 × 0.25 = 7000 > 5001
    assert decision.status == EXCLUDED
    assert "cap_5001" in decision.rules["2_margin"]


def test_rule2_equity_ref_scales_safety_line() -> None:
    # E_ref 60,000 → L = 10,002，同一品种 7000 元保证金可入池
    decision = evaluate(margin_rate=0.25, equity_ref=60000.0)
    assert decision.status == ACTIVE
    assert decision.rules["2_margin"] == "pass"


def test_rule2_missing_rate_excludes_and_warns() -> None:
    decision = evaluate(margin_rate=math.nan)
    assert decision.status == EXCLUDED
    assert "missing_margin" in decision.rules["2_margin"]
    assert "broker_margin_rate" in decision.warning


def test_rule2_hysteresis_in_pool_keeps_and_exits_after_two_days() -> None:
    # L = 5001；1.1 × L = 5501.1 在滞回区，1.2 × L = 6001.2 超过出池线
    keep = evaluate_snapshot(snapshot(), CFG, FixedMarginSource(5500.0), 20261201,
                             equity_ref=E_REF, prev_status=ACTIVE)
    assert keep.status == ACTIVE and keep.rules["2_margin"] == "pass"
    day1 = evaluate_snapshot(snapshot(), CFG, FixedMarginSource(6100.0), 20261201,
                             equity_ref=E_REF, prev_status=ACTIVE, prev_exit_days=0)
    assert day1.status == ACTIVE
    assert day1.rules["2_margin"].startswith("hysteresis_1d")
    assert day1.exit_days == 1
    day2 = evaluate_snapshot(snapshot(), CFG, FixedMarginSource(6100.0), 20261202,
                             equity_ref=E_REF, prev_status=ACTIVE, prev_exit_days=day1.exit_days)
    assert day2.status == EXCLUDED and day2.exit_days == 2
    # 出池品种不再享受滞回：直接按 L 判定
    out = evaluate_snapshot(snapshot(), CFG, FixedMarginSource(5500.0), 20261203,
                            equity_ref=E_REF, prev_status=EXCLUDED)
    assert out.status == EXCLUDED


def test_rule3_liquidity_watch_and_exclude() -> None:
    watch = evaluate(daily_volumes=(60000.0,) * 20)
    assert watch.status == WATCH and "watch_range" in watch.rules["3_liquidity"]
    excluded = evaluate(daily_volumes=(40000.0,) * 20)
    assert excluded.status == EXCLUDED and "below_exclude" in excluded.rules["3_liquidity"]
    missing = evaluate(daily_volumes=(), last_close_oi=None)
    assert missing.status == WATCH


def test_rule4_feasibility_units_points_times_multiplier_plus_fee() -> None:
    # (2 × 6 + 2 × 1) × 20 + 20 = 300 ≤ 0.92 × 600 = 552 → 通过
    assert evaluate().rules["4_feasibility"] == "pass"
    # (2 × 13 + 2 × 1) × 20 + 20 = 580 > 552 → 观察
    watch = evaluate(atr_1h=13.0)
    assert watch.rules["4_feasibility"].startswith("risk_")
    assert watch.status == WATCH
    # 手续费计入：ATR 取使主项为 540 的值，加 40 元手续费后超限
    near = evaluate(atr_1h=12.5, roundtrip_fee=40.0)
    assert near.rules["4_feasibility"] != "pass"


def test_rule5_granularity_watch() -> None:
    decision = evaluate(atr_1h=3.0)  # 3 / 1 = 3 跳 < 6
    assert decision.status == WATCH
    assert decision.rules["5_granularity"].startswith("atr_ticks_")


def test_rule6_limit_lock_excludes_and_countdown() -> None:
    assert evaluate(lock_exclude_days=3).status == EXCLUDED
    assert next_lock_exclude_days(True, 0, 5) == 5
    assert next_lock_exclude_days(False, 5, 5) == 4
    assert next_lock_exclude_days(False, 0, 5) == 0


def test_is_limit_locked_two_tick_tolerance() -> None:
    # 封板容差 2 跳（设计 §4.2 口径、§2.5 limit_lock_tol_ticks）
    assert is_limit_locked(1500.0, 1500.0, 1.0, upper_limit=1500.0) is True
    assert is_limit_locked(1500.0, 1500.0, 1.0, upper_limit=1502.0) is True
    assert is_limit_locked(1500.0, 1500.0, 1.0, lower_limit=1498.0) is True
    assert is_limit_locked(1500.0, 1500.0, 1.0, upper_limit=1503.0) is False
    assert is_limit_locked(1500.0, 1499.0, 1.0, upper_limit=1500.0) is False


def test_rule7_data_gap_watch() -> None:
    decision = evaluate(data_clean=False)
    assert decision.status == WATCH and decision.rules["7_data"] == "data_gap"


def test_rule8_min_open_volume_excludes() -> None:
    assert evaluate(open_min_limit=2).status == EXCLUDED
    assert evaluate(open_min_market=3).status == EXCLUDED
    assert evaluate(open_min_limit=1, open_min_market=1).status == ACTIVE


def test_rule9_permission() -> None:
    assert evaluate(exchange="").rules["9_permission"] == "missing_exchange"
    assert evaluate(exchange="INE").status == EXCLUDED
    assert evaluate(exchange="CFFEX").status == EXCLUDED
    assert evaluate(exchange="DCE").rules["9_permission"] == "pass"


def test_rule10_warmup_excludes() -> None:
    decision = evaluate(warmed=False)
    assert decision.status == EXCLUDED
    assert decision.rules["10_warmup"] == "WARMUP"


def test_group_limits_cluster_sector_and_pairs() -> None:
    products = CFG.universe.products
    # FG 与 SA 同属玻璃纯碱簇
    assert check_group_limits("FG", 1, [("SA", 1)], products)[0] is False
    # 农产品板块最多 2 个：已有 c、m 后 y（同板块）被拒
    ok, reason = check_group_limits("y", 1, [("c", 1), ("m", 1)], products)
    assert ok is False and reason == "sector_limit"
    # 同板块同方向一条 → 允许
    assert check_group_limits("y", 1, [("c", 1)], products)[0] is True
    # 同品种已持有 → 拒绝
    assert check_group_limits("FG", -1, [("FG", 1)], products)[0] is False
    # 月度复核合并簇后按新簇限制
    ok, reason = check_group_limits("FG", 1, [("MA", 1)], products, {"MA": "玻璃纯碱"})
    assert ok is False and reason.startswith("cluster_limit")
    # 相关对：只做两两限制
    ok, reason = check_group_limits("FG", 1, [("MA", 1)], products, None, [("FG", "MA")])
    assert ok is False and reason == "corr_pair:MA"


def test_correlation_pairs_not_transitive() -> None:
    index = pd.RangeIndex(60)
    base = pd.Series([0.01 * (-1) ** i for i in index])
    frame = pd.DataFrame(
        {
            "a": base,
            "b": base * 1.01,
            "c": base * 1.02,
            "d": pd.Series([0.0, 0.01] * 30),
        },
        index=index,
    )
    pairs = correlation_pairs(frame, window=60, threshold=0.7)
    assert frozenset(("a", "b")) in pairs
    assert frozenset(("b", "c")) in pairs
    assert frozenset(("a", "d")) not in pairs
    assert frozenset(("d", "a")) not in pairs


def test_quote_margin_source_and_fallback() -> None:
    quote = QuoteMarginSource(lambda product: 4800.0)
    estimate = quote.estimate("FG", 1400.0, 20.0)
    assert estimate.margin_per_lot == pytest.approx(4800.0) and estimate.source == MARGIN_QUOTE
    missing = QuoteMarginSource(lambda product: None).estimate("FG", 1400.0, 20.0)
    assert not missing.usable

    # 账户专属保证金率 = 交易所 + 1%：quote.margin × (1 + 0.01 / rate)
    marked = QuoteMarginSource(lambda product: 3360.0, margin_add=0.01)
    assert marked.estimate("FG", 1400.0, 20.0).margin_per_lot == pytest.approx(3640.0)

    warnings: list[str] = []
    scenario = ScenarioMarginSource(lambda product, price: 4200.0, quote, warnings.append)
    assert scenario.estimate("FG", 1400.0, 20.0).source == MARGIN_SCENARIO

    def boom(product: str, price: float):
        raise RuntimeError("scenario 不可用")

    fallback = ScenarioMarginSource(boom, quote, warnings.append)
    result = fallback.estimate("FG", 1400.0, 20.0)
    assert result.margin_per_lot == pytest.approx(4800.0)
    assert result.source == MARGIN_QUOTE and result.warning.startswith("WARN")
    assert warnings and "WARN" in warnings[-1]


def test_backtest_margin_uses_real_price_not_adjusted() -> None:
    source = BacktestMarginSource(make_costs(0.12))
    low = source.estimate("FG", 1400.0, 20.0)
    high = source.estimate("FG", 1540.0, 20.0)
    assert low.margin_per_lot == pytest.approx(3360.0)
    assert high.margin_per_lot == pytest.approx(3696.0)
    assert high.margin_per_lot > low.margin_per_lot
    # 压力情景加收 1 个百分点
    stress = BacktestMarginSource(make_costs(0.12), margin_add_stress=0.01)
    assert stress.estimate("FG", 1400.0, 20.0).margin_per_lot == pytest.approx(3640.0)


def test_backtest_margin_falls_back_to_snapshot_when_no_override() -> None:
    """D-26 回归：品种无 [products] 覆盖时按快照当前上市合约反算（设计 §7.2）。"""
    costs = replace(CFG.costs, products={})
    contracts = {
        "CZCE.FG509": {
            "expired": False,
            "margin": 2800.0,
            "pre_settlement": 1400.0,
            "volume_multiple": 20.0,
            "expire_datetime": 1790000000.0,
        },
        "CZCE.FG601": {
            "expired": True,
            "margin": None,
            "pre_settlement": 1500.0,
            "volume_multiple": 20.0,
            "expire_datetime": 1600000000.0,
        },
    }
    source = BacktestMarginSource(costs, contracts=contracts)
    estimate = source.estimate("FG", 1400.0, 20.0)
    expected_rate = 2800.0 / (1400.0 * 20.0) + float(costs.broker.margin_add)
    assert estimate.margin_per_lot == pytest.approx(1400.0 * 20.0 * expected_rate)
    assert estimate.source == MARGIN_QUOTE
    assert math.isfinite(estimate.margin_per_lot)


def test_universe_filter_effective_day_status_and_hysteresis() -> None:
    flt = UniverseFilter(CFG, BacktestMarginSource(make_costs(0.12)))
    assert flt.status("FG") == EXCLUDED  # 未计算时按不可交易处理
    decisions = flt.evaluate(
        20261201, {"FG": snapshot(), "SA": snapshot(product="SA")}, equity_ref=E_REF
    )
    assert flt.effective_day == 20261201
    assert flt.equity_ref_value == pytest.approx(E_REF)
    assert flt.tradable("FG") is True
    assert "FG" in flt.active_products()
    assert set(decisions["SA"].rules) >= {"1_expiry", "9_permission", "10_warmup"}
    # 已在池后保证金上抬到滞回区：仍保持 ACTIVE；连续两日超 1.15L 才出池
    source = FixedMarginSource(4900.0)
    flt2 = UniverseFilter(CFG, source)
    first = flt2.evaluate(20261201, {"FG": snapshot()}, equity_ref=E_REF)
    assert first["FG"].status == ACTIVE
    source.value = 6100.0
    second = flt2.evaluate(20261202, {"FG": snapshot()}, equity_ref=E_REF)
    assert second["FG"].status == ACTIVE and second["FG"].exit_days == 1
    third = flt2.evaluate(20261203, {"FG": snapshot()}, equity_ref=E_REF)
    assert third["FG"].status == EXCLUDED


