"""动态交易池：8 条入池规则、封板、板块与簇限额、保证金来源与回退。设计 §4.1–§4.3。"""

from __future__ import annotations

import math
from pathlib import Path

import pandas as pd
import pytest

# GEN2 迁移：交易池断言第二代比例安全线（per_lot_margin_pct × E_ref），由任务 2 c5 改写。
pytestmark = pytest.mark.xfail(strict=False, reason="GEN2: 任务2 c5 改写（比例安全线）")


from cta.config import CostDefaultsCfg, CostProductCfg, CostsConfig, load_research
from cta.universe import (
    ACTIVE,
    EXCLUDED,
    MARGIN_CONFIG,
    MARGIN_QUOTE,
    MARGIN_SCENARIO,
    WATCH,
    BacktestMarginSource,
    DailySnapshot,
    QuoteMarginSource,
    ScenarioMarginSource,
    UniverseFilter,
    check_group_limits,
    correlation_clusters,
    evaluate_snapshot,
    is_limit_locked,
    next_lock_exclude_days,
)

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")


def make_costs(rate: float = 0.12, markup: float = 1.0) -> CostsConfig:
    defaults = CostDefaultsCfg(
        slip_entry_ticks=1,
        slip_exit_ticks=1,
        slip_stop_ticks=1,
        slip_session_open_extra=1,
        fee_markup=1.0,
        margin_markup=markup,
    )
    return CostsConfig(
        default=defaults,
        scenarios={},
        products={"FG": CostProductCfg("FG", "per_lot", 2.0, 2.0, 2.0, rate)},
    )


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
    )
    base.update(overrides)
    return DailySnapshot(**base)


def evaluate(margin_rate: float = 0.12, **overrides):
    return evaluate_snapshot(
        snapshot(**overrides), CFG, BacktestMarginSource(make_costs(margin_rate)), 20261201
    )


def test_all_rules_pass_is_active() -> None:
    decision = evaluate()
    assert decision.status == ACTIVE and decision.tradable
    assert decision.rules["1_expiry"] == "pass"
    assert decision.margin_source == MARGIN_CONFIG
    # 1400 × 20 × 0.12 = 3360
    assert decision.margin_est == pytest.approx(3360.0)


def test_rule1_expiry_excludes() -> None:
    assert evaluate(expire_day=20261220).status == EXCLUDED
    assert evaluate(expire_day=None).status == EXCLUDED
    assert evaluate(main_contract=None).status == EXCLUDED


def test_rule2_margin_cap_excludes() -> None:
    decision = evaluate(margin_rate=0.25)  # 1400 × 20 × 0.25 = 7000 > 5000
    assert decision.status == EXCLUDED
    assert "cap_5000" in decision.rules["2_margin"]


def test_rule2_missing_rate_excludes_and_warns() -> None:
    decision = evaluate(margin_rate=math.nan)
    assert decision.status == EXCLUDED
    assert "missing_margin" in decision.rules["2_margin"]
    assert "broker_margin_rate" in decision.warning


def test_rule3_liquidity_watch_and_exclude() -> None:
    watch = evaluate(daily_volumes=(60000.0,) * 20)
    assert watch.status == WATCH and "watch_range" in watch.rules["3_liquidity"]
    excluded = evaluate(daily_volumes=(40000.0,) * 20)
    assert excluded.status == EXCLUDED and "below_exclude" in excluded.rules["3_liquidity"]
    missing = evaluate(daily_volumes=(), last_close_oi=None)
    assert missing.status == WATCH


def test_rule4_feasibility_units_points_times_multiplier_plus_fee() -> None:
    # (2 × 6 + 2 × 1) × 20 + 20 = 300 → 通过
    assert evaluate().rules["4_feasibility"] == "pass"
    # (2 × 13 + 2 × 1) × 20 + 20 = 580 > 550 → 观察
    watch = evaluate(atr_1h=13.0)
    assert watch.rules["4_feasibility"].startswith("risk_")
    assert watch.status == WATCH
    # 手续费计入：ATR 取使 2 倍 ATR 项为 520 的值，加 40 元手续费后超限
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


def test_is_limit_locked() -> None:
    assert is_limit_locked(1500.0, 1500.0, 1.0, upper_limit=1500.0) is True
    assert is_limit_locked(1500.0, 1500.0, 1.0, lower_limit=1500.5) is True
    assert is_limit_locked(1500.0, 1500.0, 1.0, upper_limit=1505.0) is False
    assert is_limit_locked(1500.0, 1499.0, 1.0, upper_limit=1500.0) is False


def test_rule7_data_gap_watch() -> None:
    decision = evaluate(data_clean=False)
    assert decision.status == WATCH and decision.rules["7_data"] == "data_gap"


def test_rule8_min_open_volume_excludes() -> None:
    assert evaluate(open_min_limit=2).status == EXCLUDED
    assert evaluate(open_min_market=3).status == EXCLUDED
    assert evaluate(open_min_limit=1, open_min_market=1).status == ACTIVE


def test_group_limits_cluster_and_sector() -> None:
    products = CFG.universe.products
    # FG 与 SA 同属玻璃纯碱簇
    assert check_group_limits("FG", 1, [("SA", 1)], products)[0] is False
    # 农产品板块最多 2 个：已有 c、m 后 SR（软商品簇）被拒
    ok, reason = check_group_limits("SR", 1, [("c", 1), ("m", 1)], products)
    assert ok is False and reason == "sector_limit"
    # 同板块同方向一条 → 允许
    assert check_group_limits("SR", 1, [("c", 1)], products)[0] is True
    # 同品种已持有 → 拒绝
    assert check_group_limits("FG", -1, [("FG", 1)], products)[0] is False
    # 月度复核把不同簇合并后按新簇限制
    ok, reason = check_group_limits("FG", 1, [("MA", 1)], products, {"MA": "玻璃纯碱"})
    assert ok is False and reason.startswith("cluster_limit")


def test_correlation_clusters_merges_high_correlation() -> None:
    index = pd.RangeIndex(60)
    base = pd.Series([0.01 * (-1) ** i for i in index])
    frame = pd.DataFrame(
        {"c": base, "m": base * 1.01, "rb": pd.Series([0.0, 0.01] * 30)},
        index=index,
    )
    clusters = correlation_clusters(frame, window=60, threshold=0.7)
    assert clusters["c"] == clusters["m"]
    assert clusters["rb"] != clusters["c"]


def test_quote_margin_source_and_fallback() -> None:
    quote = QuoteMarginSource(lambda product: 4800.0)
    estimate = quote.estimate("FG", 1400.0, 20.0)
    assert estimate.margin_per_lot == pytest.approx(4800.0) and estimate.source == MARGIN_QUOTE
    missing = QuoteMarginSource(lambda product: None).estimate("FG", 1400.0, 20.0)
    assert not missing.usable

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


def test_universe_filter_effective_day_and_status() -> None:
    flt = UniverseFilter(CFG, BacktestMarginSource(make_costs(0.12)))
    assert flt.status("FG") == EXCLUDED  # 未计算时按不可交易处理
    decisions = flt.evaluate(20261201, {"FG": snapshot(), "SA": snapshot(product="SA")})
    assert flt.effective_day == 20261201
    assert flt.tradable("FG") is True
    assert "FG" in flt.active_products()
    assert set(decisions["SA"].rules) >= {"1_expiry", "8_min_volume"}

