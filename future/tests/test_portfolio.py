"""信号仲裁：先退出后开仓、品种锁、同品种冲突、排序、逐笔校验与影子账本。设计 §5.10、§5.11。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from cta.config import load_research
from cta.models import PositionState
from cta.portfolio import (
    DROP_CONFLICT,
    IGNORE_OWNER,
    IGNORE_REVERSE,
    REJECT_RISK,
    ArbitrationContext,
    Portfolio,
)
from cta.risk import OrderFacts, Reservation, RiskEngine, RiskState
from cta.strategies.base import entry_signal, exit_signal

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
RISK = RiskEngine(CFG)
PORTFOLIO = Portfolio(CFG, RISK)

SYMBOLS = {
    "FG": "CZCE.FG509", "SA": "CZCE.SA509", "MA": "CZCE.MA509",
    "TA": "CZCE.TA509", "c": "DCE.c2601", "rb": "SHFE.rb2605", "m": "DCE.m2601",
}
UNIVERSE = {name: "ACTIVE" for name in SYMBOLS}


def facts(**overrides) -> OrderFacts:
    base = dict(
        product="FG", direction=1, price=1400.0, stop_dist=12.0, atr_1h=6.0,
        price_tick=1.0, multiplier=20.0, margin_est=3360.0,
        open_fee=2.0, close_fee=2.0, close_today_fee=2.0,
    )
    base.update(overrides)
    return OrderFacts(**base)


FACTS = {
    name: facts(product=name, price=1400.0 + index * 100.0)
    for index, name in enumerate(SYMBOLS)
}


def held(product: str, strategy: str = "A", direction: int = 1) -> Reservation:
    return Reservation(f"{strategy}:{product}:held", product, strategy, direction, 3360.0, 284.0)


def context(state: RiskState | None = None, **overrides) -> ArbitrationContext:
    base = dict(
        state=state if state is not None else RiskState(equity=30000.0),
        symbols=SYMBOLS,
        facts=FACTS,
        universe=UNIVERSE,
        strategy_max_slots={"A": 2, "B": 2, "C": 1, "D": 1},
    )
    base.update(overrides)
    return ArbitrationContext(**base)


def entry(product: str = "FG", strategy: str = "A", direction: int = 1, score: float = 0.0):
    return entry_signal(
        strategy=strategy, scale="normal", product=product, period="1h", direction=direction,
        bar_datetime=1_000_000, ref_price=1400.0, atr=6.0, stop_price=1388.0, score=score,
    )


def test_exits_are_emitted_before_entries_and_free_slot() -> None:
    state = RiskState(equity=30000.0)
    state.held["FG"] = held("FG")
    state.strategy_slots["A"] = 1
    ctx = context(state)
    signals = [
        entry("MA", strategy="B"),
        exit_signal(strategy="A", scale="normal", product="FG", period="1h", direction=1,
                    bar_datetime=1_000_000, ref_price=1395.0, atr=6.0),
    ]
    intents = PORTFOLIO.arbitrate(signals, ctx)
    assert [intent.action for intent in intents] == ["CLOSE", "OPEN"]
    assert intents[0].product == "FG" and intents[1].product == "MA"
    assert "FG" not in state.held  # 先退出后开仓：槽位立即释放


def test_product_lock_blocks_other_strategy() -> None:
    state = RiskState(equity=30000.0)
    state.held["FG"] = held("FG", strategy="A")
    ctx = context(state)
    intents = PORTFOLIO.arbitrate([entry("FG", strategy="B")], ctx)
    assert intents == []
    assert PORTFOLIO.shadow[-1].reason == IGNORE_OWNER


def test_non_owner_exit_is_ignored() -> None:
    state = RiskState(equity=30000.0)
    state.held["FG"] = held("FG", strategy="A")
    ctx = context(state)
    signals = [exit_signal(strategy="B", scale="normal", product="FG", period="1h", direction=1,
                           bar_datetime=1_000_000, ref_price=1395.0, atr=6.0)]
    assert PORTFOLIO.arbitrate(signals, ctx) == []
    assert PORTFOLIO.shadow[-1].reason == IGNORE_OWNER


def test_opposite_entries_same_product_are_all_dropped() -> None:
    ctx = context()
    intents = PORTFOLIO.arbitrate([entry("FG", "A", 1), entry("FG", "B", -1)], ctx)
    assert intents == []
    assert [record.reason for record in PORTFOLIO.shadow[-2:]] == [DROP_CONFLICT, DROP_CONFLICT]


def test_same_direction_keeps_highest_priority() -> None:
    ctx = context()
    intents = PORTFOLIO.arbitrate([entry("FG", "A", 1), entry("FG", "B", 1)], ctx)
    assert len(intents) == 1
    assert intents[0].intent_id.startswith("B:")  # B 的 priority 1 高于 A 的 2


def test_reverse_signal_does_not_flip_position() -> None:
    state = RiskState(equity=30000.0)
    state.held["FG"] = held("FG", strategy="A", direction=1)
    ctx = context(state)
    intents = PORTFOLIO.arbitrate([entry("FG", "A", -1)], ctx)
    assert intents == []
    assert PORTFOLIO.shadow[-1].reason == IGNORE_REVERSE


def test_ranking_and_tie_break_by_risk_money() -> None:
    ctx = context()
    intents = PORTFOLIO.arbitrate([entry("MA", "C"), entry("FG", "A", score=1.0)], ctx)
    assert [intent.product for intent in intents] == ["FG", "MA"]  # A 的 rank 更高


def test_watch_status_signal_rejected_into_shadow() -> None:
    ctx = context(universe={"FG": "WATCH"})
    assert PORTFOLIO.arbitrate([entry("FG")], ctx) == []
    assert PORTFOLIO.shadow[-1].reason.startswith(REJECT_RISK)


def test_strategy_allow_open_false_blocks() -> None:
    ctx = context(strategy_allow_open={"A": False})
    assert PORTFOLIO.arbitrate([entry("FG")], ctx) == []
    assert PORTFOLIO.shadow[-1].reason == IGNORE_OWNER


def test_pending_product_is_not_opened_twice() -> None:
    state = RiskState(equity=30000.0)
    state.pending["A:FG:1"] = held("FG", strategy="A")
    ctx = context(state)
    assert PORTFOLIO.arbitrate([entry("FG")], ctx) == []


def test_caution_forces_conservative_scale() -> None:
    assert PORTFOLIO.resolve_scale("A", context()) == "normal"
    assert PORTFOLIO.resolve_scale("A", context(guard_state="CAUTION")) == "conservative"
    assert PORTFOLIO.resolve_scale("A", context(conditional=True)) == "conservative"
    assert PORTFOLIO.resolve_scale("A", context(strategy_scale_cap={"A": "conservative"})) == "conservative"
    # overlay 只能往保守方向限制，不能把 conservative 放松
    assert PORTFOLIO.resolve_scale("A", context(strategy_scale_cap={"A": "aggressive"})) == "normal"


# -- 第二代：priority_base = 9、确定性并列、尺度切换不改状态（任务 2 c9） -----------

def test_priority_base_nine_rank_formula() -> None:
    cfg = CFG.settings.portfolio
    assert cfg.priority_base == 9
    # rank = (9 − priority) × 0.2 + score × 0.8；A 的 priority = 2
    signal = entry("FG", "A", score=0.5)
    assert PORTFOLIO.rank(signal) == pytest.approx((9 - 2) * 0.2 + 0.5 * 0.8)


def test_tie_break_is_deterministic_by_product_code() -> None:
    # 同一策略同一 rank、同 risk_money 与 margin：按品种代码字典序（FG < MA < SA）
    ctx = context(RiskState(equity=30000.0), strategy_max_slots={"A": 3})
    intents = PORTFOLIO.arbitrate(
        [entry("SA", "A", score=0.2), entry("MA", "A", score=0.2), entry("FG", "A", score=0.2)],
        ctx,
    )
    assert [intent.product for intent in intents] == ["FG", "MA", "SA"]


def test_scale_switch_keeps_strategy_state_and_records_usage() -> None:
    from cta.strategies.base import IDLE, Strategy

    class CounterStrategy(Strategy):
        name = "A"

        def __init__(self) -> None:
            super().__init__(CFG, "normal")
            self.counter = 7
            self.machine.state = IDLE

        def warmup_bars(self) -> dict[str, int]:
            return {"1h": 10}

        def on_bar(self, ctx, bar):  # noqa: ANN001 - 测试替身
            return []

    strategy = CounterStrategy()
    params_before = dict(strategy.params)
    assert strategy.set_scale("conservative") == "conservative"
    # 只替换参数，不重置状态机与内部计数（设计 §5.14）
    assert strategy.counter == 7
    assert strategy.machine.state == IDLE
    assert dict(strategy.params) != params_before
    assert strategy.params == dict(CFG.strategies.strategies["A"].params["conservative"])

    # 通过校验的信号记录实际使用尺度
    PORTFOLIO.scale_usage.clear()
    state = RiskState(equity=30000.0)
    ctx = context(state)
    assert len(PORTFOLIO.arbitrate([entry("FG", "A")], ctx)) == 1
    assert PORTFOLIO.scale_usage["A"]["normal"] == 1
    PORTFOLIO.arbitrate([entry("MA", "A")], context(RiskState(equity=30000.0), guard_state="CAUTION"))
    assert PORTFOLIO.scale_usage["A"]["conservative"] == 1
