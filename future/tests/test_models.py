"""数据结构字段名与设计 §2.6 逐一比对。"""

from __future__ import annotations

import dataclasses

from cta import models

BAR_FIELDS = [
    "product",
    "period",
    "datetime",
    "trading_day",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "open_oi",
    "close_oi",
    "contract",
]
SIGNAL_FIELDS = [
    "signal_id",
    "strategy",
    "scale",
    "product",
    "period",
    "kind",
    "direction",
    "bar_datetime",
    "ref_price",
    "atr",
    "risk_period",
    "stop_price",
    "stop_dist",
    "ladder_step",
    "score",
    "reason",
]
INTENT_FIELDS = [
    "intent_id",
    "product",
    "symbol",
    "action",
    "direction",
    "ref_price",
    "stop_dist",
    "strategy",
    "scale",
    "risk_period",
    "risk_atr",
    "ladder_step",
    "reason",
]
FILL_FIELDS = [
    "order_id",
    "intent_id",
    "symbol",
    "direction",
    "offset",
    "price",
    "volume",
    "commission",
    "trade_time",
    "trading_day",
]
POSITION_FIELDS = [
    "product",
    "symbol",
    "strategy",
    "scale",
    "direction",
    "volume",
    "entry_price",
    "entry_time",
    "entry_trading_day",
    "entry_atr",
    "initial_stop",
    "stop",
    "risk_period",
    "ladder_step",
    "ladder_stop",
    "r_price",
    "r_money",
    "mfe_price",
    "mae_price",
    "bars_held",
    "phase",
    "phase_before_roll",
    "signal_id",
    "order_ids",
    "roll_count",
    "exit_reason",
]
ROLL_EVENT_FIELDS = ["product", "trading_day", "old", "new", "gap"]
ROLL_PLAN_FIELDS = ["product", "decided_day", "execute_day", "old", "new", "forced"]
SYNC_FIELDS = [
    "symbol",
    "period",
    "rows",
    "first",
    "last",
    "dropped_nan",
    "overlap_diff",
    "gaps",
    "ok",
    "error",
]


def fields_of(cls) -> list[str]:
    return [field.name for field in dataclasses.fields(cls)]


def test_field_lists() -> None:
    assert fields_of(models.Bar) == BAR_FIELDS
    assert fields_of(models.Signal) == SIGNAL_FIELDS
    assert fields_of(models.OrderIntent) == INTENT_FIELDS
    assert fields_of(models.Fill) == FILL_FIELDS
    assert fields_of(models.PositionState) == POSITION_FIELDS
    assert fields_of(models.RollEvent) == ROLL_EVENT_FIELDS
    assert fields_of(models.RollPlan) == ROLL_PLAN_FIELDS
    assert fields_of(models.SyncReport) == SYNC_FIELDS


def test_frozen_flags() -> None:
    for cls in (models.Bar, models.Signal, models.Fill, models.RollEvent, models.RollPlan, models.SyncReport):
        assert dataclasses.is_dataclass(cls)
        assert cls.__dataclass_params__.frozen is True, cls.__name__
    for cls in (models.OrderIntent, models.PositionState):
        assert cls.__dataclass_params__.frozen is False, cls.__name__


def test_position_defaults() -> None:
    position = models.PositionState(
        product="FG",
        symbol="CZCE.FG509",
        strategy="A",
        scale="normal",
        direction=1,
        volume=1,
        entry_price=1000.0,
        entry_time=0,
        entry_trading_day=20261201,
        entry_atr=10.0,
        initial_stop=980.0,
        stop=980.0,
        risk_period="1h",
        ladder_step=None,
        ladder_stop=None,
        r_price=20.0,
        r_money=400.0,
        mfe_price=1000.0,
        mae_price=1000.0,
        bars_held=0,
        phase="INITIAL",
        phase_before_roll="",
        signal_id="A:FG:1:1:ENTRY",
    )
    assert position.order_ids == []
    assert position.roll_count == 0
    assert position.exit_reason == ""
