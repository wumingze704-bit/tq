"""Regression tests for defects found by the independent audit (00 audit).

Covers: fixed research window (P11), snapshot-based margin rate (P10), E_ref in risk
context, monthly correlation pairs, pool rules 1/6/7, PRICE_SPIKE blocks entries only,
same-day exit deferral, roll block by next-contract OI, H4 warmup, and data read limit.
All offline, synthetic data only.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from backtest.costs import CostModel
from backtest.engine import BacktestEngine, run_backtest
from backtest.run import research_window_days
from cta.broker.sim import limit_prices
from cta.data.roll import RollMap
from cta.models import Bar, Signal
from cta.portfolio import ArbitrationContext
from cta.risk import RiskEngine, RiskState
from cta.strategies.base import Strategy, StrategyContext, entry_signal, exit_signal
from cta.universe import DailySnapshot, MarginEstimate, MarginSource, evaluate_snapshot
from tests.test_engine import (
    CFG,
    NEW,
    OLD,
    PRODUCT,
    bars_frame,
    contracts_meta,
    day_int,
    make_store,
    rolls_frame,
    trading_days,
)

ROOT = Path(__file__).resolve().parents[1]

NORMAL = "normal"


class NoopStrategy(Strategy):
    name = "NOOP"
    PRODUCTS = (PRODUCT,)

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": 5, "1d": 5}

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        return []


class FixedMargin(MarginSource):
    def __init__(self, value: float = 1000.0) -> None:
        self.value = float(value)

    def estimate(self, product, price, multiplier) -> MarginEstimate:
        return MarginEstimate(self.value, "test")


def _engine(store, strategies, *, data_end, trade_start=None, products=None) -> BacktestEngine:
    return BacktestEngine(
        CFG,
        store,
        strategies,
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=data_end,
        trade_start=trade_start,
        no_universe=False,
        products=products,
    )


# P11 ------------------------------------------------------------------------
def test_research_window_is_fixed_and_ignores_late_listings() -> None:
    calendar: list[int] = []
    current = date(2018, 1, 1)
    while current <= date(2025, 12, 31):
        calendar.append(current.year * 10000 + current.month * 100 + current.day)
        current += timedelta(days=1)
    ledger = {"data": {"research_start": 20180116}}
    days = research_window_days(ledger, calendar, 20260529)
    assert days[0] == 20180116
    assert days[-1] == 20251231
    assert 20230101 in days


# P10 ------------------------------------------------------------------------
def test_engine_margin_uses_snapshot_rate_not_bar_price(tmp_path: Path) -> None:
    days = trading_days(count=30)
    frame = bars_frame(days, OLD, start_price=3000.0)
    meta = contracts_meta()  # margin 3000 / pre_settlement 3000 / mult 10 -> rate 0.11
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days), contracts=meta)
    engine = _engine(store, [NoopStrategy(CFG, NORMAL)], data_end=day_int(days[-1]))
    engine.current_day = day_int(days[-1])
    row = engine._frames[PRODUCT].iloc[-1]
    facts = engine._facts(PRODUCT, str(row["contract"]), row)
    price = float(row["close"]) - float(row["adj"])
    rate = 3000.0 / (3000.0 * 10.0) + float(CFG.costs.broker.margin_add)
    assert facts.margin_est == pytest.approx(price * 10.0 * rate)


# E_ref ----------------------------------------------------------------------
def test_risk_context_receives_equity_ref() -> None:
    state = RiskState(equity=40000.0)
    ctx = ArbitrationContext(state=state, symbols={}, facts={}, equity_ref=30000.0).risk_context()
    assert ctx.ref_equity == 30000.0
    assert RiskEngine(CFG).r_max(ctx) == pytest.approx(CFG.settings.risk.per_trade_pct * 30000.0)


def test_engine_equity_ref_comes_from_guard(tmp_path: Path) -> None:
    days = trading_days(count=20)
    store = make_store(tmp_path, {OLD: bars_frame(days, OLD)}, rolls_frame(days))
    engine = _engine(store, [NoopStrategy(CFG, NORMAL)], data_end=day_int(days[-1]))
    engine.guard.on_day_close(28000.0, trading_day=day_int(days[0]))
    assert engine._equity_ref() == pytest.approx(engine.guard.equity_ref())


# Monthly correlation pairs ---------------------------------------------------
class TwoProductNoop(Strategy):
    name = "NOOP2"
    PRODUCTS = (PRODUCT, "m")

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": 5, "1d": 5}

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        return []


def test_month_end_correlation_pairs_are_computed(tmp_path: Path) -> None:
    days = trading_days(start="2026-01-05", count=25)
    frame = bars_frame(days, OLD)
    other = "DCE.m2701"
    store = make_store(tmp_path, {OLD: frame, other: bars_frame(days, other)}, rolls_frame(days))
    store.save_rolls(
        "m", pd.DataFrame({"trading_day": [day_int(d) for d in days], "contract": other})
    )
    engine = _engine(
        store, [TwoProductNoop(CFG, NORMAL)], data_end=day_int(days[-1]), products=[PRODUCT, "m"]
    )
    month_end = [d for d in days if d.month == 1][-1]
    engine.current_day = day_int(month_end)
    engine._update_correlation(engine.current_day)
    assert frozenset((PRODUCT, "m")) in engine.correlation_pairs


# Pool rule 1 -----------------------------------------------------------------
def _snapshot(expire_day: int):
    return DailySnapshot(
        product=PRODUCT,
        main_contract=OLD,
        expire_day=expire_day,
        daily_volumes=tuple([150000.0] * 20),
        last_close_oi=200000.0,
        atr_1h=12.0,
        price_tick=1.0,
        multiplier=10.0,
        roundtrip_fee=6.0,
        open_min_limit=1,
        open_min_market=1,
        data_clean=True,
        lock_exclude_days=0,
        price=3000.0,
        exchange="DCE",
        warmed=True,
    )


def test_rule1_excludes_month_before_delivery_even_if_more_than_30_days() -> None:
    decision = evaluate_snapshot(
        _snapshot(20260331), CFG, FixedMargin(), 20260202, equity_ref=30000.0
    )
    assert decision.status == "EXCLUDED"
    assert decision.rules["1_expiry"] == "delivery_window"


# Pool rule 6 -----------------------------------------------------------------
def test_locked_recent_requires_limit_distance(tmp_path: Path) -> None:
    days = trading_days(count=6)
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    engine = _engine(store, [NoopStrategy(CFG, NORMAL)], data_end=day_int(days[-1]))
    pct = engine.market.limit_pct(PRODUCT)
    assert pct is not None and math.isfinite(pct)
    last_day = days[-1]
    prev_close = float(frame[frame["trading_day"] < day_int(last_day)]["close"].iloc[-1])
    up, _down = limit_prices(prev_close, pct)
    adjusted = frame.copy()
    mask = adjusted["trading_day"] == day_int(last_day)
    adjusted.loc[mask, ["open", "high", "low", "close"]] = up
    store.save_atomic(OLD, "1h", adjusted)
    engine2 = _engine(store, [NoopStrategy(CFG, NORMAL)], data_end=day_int(last_day))
    assert engine2.market.locked_recent(PRODUCT, day_int(last_day), 3, 2.0) is True

    quiet = frame.copy()
    mask = quiet["trading_day"] == day_int(last_day)
    quiet.loc[mask, ["open", "high", "low", "close"]] = prev_close
    store.save_atomic(OLD, "1h", quiet)
    engine3 = _engine(store, [NoopStrategy(CFG, NORMAL)], data_end=day_int(last_day))
    assert engine3.market.locked_recent(PRODUCT, day_int(last_day), 3, 2.0) is False


# Pool rule 7 -----------------------------------------------------------------
def test_rule7_looks_back_full_window_not_only_today(tmp_path: Path) -> None:
    days = trading_days(start="2026-01-05", count=80)
    slots = ("09:00", "10:00", "11:00", "13:30", "14:00")
    gap_index = len(days) - 6
    skip = {(day_int(days[gap_index]), clock) for clock in slots[:3]}
    frame = bars_frame(days, OLD, volume=150000, close_oi=200000, skip=skip)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    engine = _engine(store, [NoopStrategy(CFG, NORMAL)], data_end=day_int(days[-1]))
    engine.run()
    decision = engine.universe_decision.get(PRODUCT)
    assert decision is not None
    assert decision.rules["7_data"] != "pass"
    assert decision.status in {"WATCH", "EXCLUDED"}


# PRICE_SPIKE: entries blocked, exits kept -----------------------------------
class BothKinds(Strategy):
    name = "BK"
    PRODUCTS = (PRODUCT,)

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": 5, "1d": 5}

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        atr = ctx.atr(bar.product, "1h")
        if not math.isfinite(atr) or atr <= 0:
            return []
        return [
            entry_signal(
                strategy=self.name,
                scale=self.scale,
                product=bar.product,
                period="1h",
                direction=1,
                bar_datetime=bar.datetime,
                ref_price=float(bar.close),
                atr=float(atr),
                stop_price=float(bar.close) - float(atr),
                reason="BK_ENTRY",
            ),
            exit_signal(
                strategy=self.name,
                scale=self.scale,
                product=bar.product,
                period="1h",
                direction=1,
                bar_datetime=bar.datetime,
                ref_price=float(bar.close),
                atr=float(atr),
                reason="BK_EXIT",
            ),
        ]


def test_price_spike_blocks_entries_but_not_exits(tmp_path: Path) -> None:
    from cta.clock import from_ns

    days = trading_days(count=12)
    frame = bars_frame(days, OLD)
    spike_day = days[8]
    mask = frame["trading_day"] == day_int(spike_day)
    frame.loc[mask, "high"] = frame.loc[mask, "high"] + 500.0
    frame.loc[mask, "low"] = frame.loc[mask, "low"] - 500.0
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    engine = _engine(
        store, [BothKinds(CFG, NORMAL)], data_end=day_int(days[-1]), products=[PRODUCT]
    )
    captured: list[tuple[str, int]] = []
    engine.portfolio.arbitrate = lambda signals, ctx: (  # type: ignore[assignment]
        captured.extend((str(s.kind), int(s.bar_datetime)) for s in signals) or []
    )
    engine.run()
    kinds = [
        kind
        for kind, stamp in captured
        if from_ns(int(stamp)).date().isoformat() == spike_day.isoformat()
    ]
    assert "EXIT" in kinds
    assert "ENTRY" not in kinds


# Same-day strategy exit deferral --------------------------------------------
class SameDayExit(Strategy):
    name = "SD"
    PRODUCTS = (PRODUCT,)

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": 5, "1d": 5}

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        from cta.clock import from_ns

        atr = ctx.atr(bar.product, "1h")
        if not math.isfinite(atr) or atr <= 0:
            return []
        position = ctx.position(self.name, bar.product)
        clock = from_ns(int(bar.datetime)).strftime("%H:%M")
        if position is None and clock == "09:00":
            return [
                entry_signal(
                    strategy=self.name,
                    scale=self.scale,
                    product=bar.product,
                    period="1h",
                    direction=1,
                    bar_datetime=bar.datetime,
                    ref_price=float(bar.close),
                    atr=float(atr),
                    stop_price=float(bar.close) - 20.0,
                    reason="SD_ENTRY",
                )
            ]
        if position is not None and clock == "13:30":
            return [
                exit_signal(
                    strategy=self.name,
                    scale=self.scale,
                    product=bar.product,
                    period="1h",
                    direction=1,
                    bar_datetime=bar.datetime,
                    ref_price=float(bar.close),
                    atr=float(atr),
                    reason="SD_EXIT",
                )
            ]
        return []


def test_same_day_strategy_exit_is_deferred(tmp_path: Path) -> None:
    days = trading_days(start="2026-01-05", count=90)
    store = make_store(
        tmp_path,
        {OLD: bars_frame(days, OLD, step=0.0, volume=150000, close_oi=200000)},
        rolls_frame(days),
    )
    result = run_backtest(
        CFG,
        store,
        [SameDayExit(CFG, NORMAL)],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=day_int(days[-1]),
        products=[PRODUCT],
    )
    assert result.trades
    trade = result.trades[0]
    assert int(trade["exit_trading_day"]) > int(trade["entry_trading_day"])


# Roll block by next-contract OI ---------------------------------------------
def test_roll_block_uses_next_contract_oi_without_upcoming_switch(tmp_path: Path) -> None:
    days = trading_days(count=40)
    store = make_store(
        tmp_path, {OLD: bars_frame(days, OLD), NEW: bars_frame(days, NEW)}, rolls_frame(days)
    )
    store.save_atomic(
        OLD,
        "1d",
        pd.DataFrame(
            {
                "datetime": [day_int(d) for d in days],
                "trading_day": [day_int(d) for d in days],
                "close_oi": [200000] * len(days),
            }
        ),
    )
    store.save_atomic(
        NEW,
        "1d",
        pd.DataFrame(
            {
                "datetime": [day_int(d) for d in days],
                "trading_day": [day_int(d) for d in days],
                "close_oi": [180000] * len(days),
            }
        ),
    )
    engine = _engine(
        store, [NoopStrategy(CFG, NORMAL)], data_end=day_int(days[-1]), products=[PRODUCT]
    )
    assert engine._compute_roll_block(PRODUCT, day_int(days[-1])) is True


# H4 warmup ------------------------------------------------------------------
class H4Warmup(Strategy):
    name = "H4W"
    PRODUCTS = (PRODUCT,)

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": 10, "h4": 300, "1d": 5}

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        return []


def test_warmup_requirements_include_h4(tmp_path: Path) -> None:
    days = trading_days(count=10)
    store = make_store(tmp_path, {OLD: bars_frame(days, OLD)}, rolls_frame(days))
    engine = _engine(store, [H4Warmup(CFG, NORMAL)], data_end=day_int(days[-1]), products=[PRODUCT])
    _bars_1h, need_days = engine._warmup_requirements(PRODUCT)
    assert need_days >= math.ceil(300 / 3)


# Data read limit ------------------------------------------------------------
def test_roll_traded_series_respects_end(tmp_path: Path) -> None:
    days = trading_days(count=10)
    store = make_store(tmp_path, {OLD: bars_frame(days, OLD)}, rolls_frame(days))
    roll = RollMap(store)
    cut = day_int(days[4])
    series = roll._traded(OLD, "1h", cut)
    assert not series.empty
    assert int(series["trading_day"].max()) <= cut


# Variant config (--config-dir) ----------------------------------------------
def test_apply_variant_config_only_strategies(tmp_path: Path) -> None:
    from backtest.run import apply_variant_config, read_config_dir as _read

    source = tmp_path / "variant"
    source.mkdir()
    text = (ROOT / "config" / "strategies.toml").read_text(encoding="utf-8")
    (source / "strategies.toml").write_text(text.replace('risk_period = "1h"', 'risk_period = "h4"', 1), encoding="utf-8")
    raw = _read(ROOT / "config")
    body = apply_variant_config(raw, source)
    assert body["strategies"]["A"]["risk_period"] == "h4"
    (source / "settings.toml").write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        apply_variant_config(raw, source)



# H4 risk-period ATR wiring --------------------------------------------------
def test_risk_atr_uses_h4_and_updates_on_h4_settlement(tmp_path: Path) -> None:
    from cta.clock import from_ns

    days = trading_days(count=40)
    store = make_store(tmp_path, {OLD: bars_frame(days, OLD)}, rolls_frame(days))
    engine = _engine(
        store, [NoopStrategy(CFG, NORMAL)], data_end=day_int(days[-1]), products=[PRODUCT]
    )
    h4 = engine._risk_atr_value(PRODUCT, "h4")
    h1 = engine._risk_atr_value(PRODUCT, "1h")
    assert h4 == pytest.approx(engine.atr_value(PRODUCT, "h4")) or (
        math.isnan(h4) and math.isnan(engine.atr_value(PRODUCT, "h4"))
    )
    assert math.isnan(h1) or h1 == pytest.approx(engine.atr_value(PRODUCT, "1h"))
    frame = engine._period_frame(PRODUCT, "h4")
    last = int(frame["available_from"].astype("int64").to_numpy()[-1])
    engine.current_dt = last
    assert engine._h4_settled(PRODUCT) is True
    engine.current_dt = int(frame["datetime"].astype("int64").to_numpy()[-1])
    assert from_ns(engine.current_dt).strftime("%H:%M") in {"09:00", "13:30", "21:00"}
    assert engine._h4_settled(PRODUCT) is False


# Post-fill margin check is wired --------------------------------------------
def test_engine_records_margin_over_cap_after_fill(tmp_path: Path, monkeypatch) -> None:
    days = trading_days(start="2026-01-05", count=90)
    store = make_store(
        tmp_path,
        {OLD: bars_frame(days, OLD, step=0.0, volume=150000, close_oi=200000)},
        rolls_frame(days),
    )
    engine = _engine(
        store, [SameDayExit(CFG, NORMAL)], data_end=day_int(days[-1]), products=[PRODUCT]
    )
    monkeypatch.setattr(engine.risk, "margin_over_cap", lambda ctx, value: "WARN test")
    result = engine.run()
    assert result.trades
    assert engine.stats.get("margin_over_cap")


# Scale usage time ------------------------------------------------------------
def test_scale_usage_time_covers_every_trading_day(tmp_path: Path) -> None:
    days = trading_days(count=40)
    store = make_store(
        tmp_path,
        {OLD: bars_frame(days, OLD, step=0.0, volume=150000, close_oi=200000)},
        rolls_frame(days),
    )
    result = run_backtest(
        CFG,
        store,
        [SameDayExit(CFG, NORMAL)],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=day_int(days[-1]),
        products=[PRODUCT],
    )
    usage = result.stats.get("scale_usage_time") or {}
    total = sum(sum(bucket.values()) for bucket in usage.values())
    assert usage and total == len(result.equity_daily)




