"""换月表、加法前复权与持仓换月计划。设计 §3.5、§6.2。"""

from __future__ import annotations

import pandas as pd
import pytest

from cta.data.roll import RollMap, RollConfig, roll_plan
from cta.data.store import KlineStore
from tests.fixtures.synth import ns


def write_series(store: KlineStore, symbol: str, rows: list[tuple[int, float, int]]) -> None:
    """rows = (trading_day, close, volume)，时间取每个交易日的 09:00。"""
    frame = pd.DataFrame(
        [
            {
                "datetime": ns(f"{str(day)[:4]}-{str(day)[4:6]}-{str(day)[6:]} 09:00"),
                "trading_day": day,
                "open": close,
                "high": close,
                "low": close,
                "close": close,
                "volume": volume,
                "open_oi": 100,
                "close_oi": 100,
            }
            for day, close, volume in rows
        ]
    )
    store.save_atomic(symbol, "1h", frame)


@pytest.fixture()
def store(tmp_path) -> KlineStore:
    store = KlineStore(tmp_path)
    store.save_contracts({"DCE.c2501": {"price_tick": 1.0}, "DCE.c2505": {"price_tick": 1.0}})
    store.save_rolls("c", pd.DataFrame({"trading_day": [20261201, 20261204], "contract": ["DCE.c2501", "DCE.c2505"]}))
    write_series(
        store,
        "KQ.m@DCE.c",
        [(20261201, 100.0, 10), (20261202, 102.0, 10), (20261203, 104.0, 10), (20261204, 112.0, 10)],
    )
    write_series(store, "DCE.c2501", [(20261201, 100.0, 10), (20261202, 102.0, 10), (20261203, 999.0, 0)])
    write_series(store, "DCE.c2505", [(20261203, 110.0, 10), (20261204, 112.0, 10)])
    return store


def test_main_contract(store: KlineStore) -> None:
    rollmap = RollMap(store)
    assert rollmap.main_contract("c", 20261203) == "DCE.c2501"
    assert rollmap.main_contract("c", 20261204) == "DCE.c2505"
    assert rollmap.main_contract("c", 20261101) == "DCE.c2501"


def test_gap_uses_last_bar_with_volume(store: KlineStore) -> None:
    rollmap = RollMap(store)
    # 换月日 20261204：c2501 前一日最后一根有成交 1H 为 20261202 的 102（20261203 无成交）
    assert rollmap.gap_between("DCE.c2501", "DCE.c2505", 20261204) == pytest.approx(110.0 - 102.0)


def test_adjusted_series(store: KlineStore) -> None:
    rollmap = RollMap(store)
    adjusted = rollmap.adjusted("c", "1h")
    # gap = close_c2505(20261203)=110 − close_c2501 最后一根有成交(20261202)=102 → 8
    assert list(adjusted["close"]) == pytest.approx([108.0, 110.0, 112.0, 112.0])
    assert list(adjusted["adj"]) == pytest.approx([8.0, 8.0, 8.0, 0.0])
    assert list(adjusted["contract"]) == ["DCE.c2501", "DCE.c2501", "DCE.c2501", "DCE.c2505"]
    assert list(adjusted["open"]) == pytest.approx([108.0, 110.0, 112.0, 112.0])


def test_anchor_no_future(store: KlineStore) -> None:
    rollmap = RollMap(store)
    before = rollmap.adjusted("c", "1h", end=20261203)
    assert list(before["adj"]) == pytest.approx([0.0, 0.0, 0.0])
    # 在 E 之后追加一次换月，E 之前的结果不变
    store.save_rolls(
        "c",
        pd.DataFrame(
            {"trading_day": [20261201, 20261204, 20261205], "contract": ["DCE.c2501", "DCE.c2505", "DCE.c2509"]}
        ),
    )
    write_series(store, "DCE.c2509", [(20261204, 130.0, 10), (20261205, 131.0, 10)])
    write_series(
        store,
        "KQ.m@DCE.c",
        [
            (20261201, 100.0, 10),
            (20261202, 102.0, 10),
            (20261203, 104.0, 10),
            (20261204, 112.0, 10),
            (20261205, 131.0, 10),
        ],
    )
    after = rollmap.adjusted("c", "1h", end=20261203)
    pd.testing.assert_frame_equal(before.reset_index(drop=True), after.reset_index(drop=True))


def test_adjusted_consistency(store: KlineStore) -> None:
    rollmap = RollMap(store)
    worst_ticks = rollmap.adjusted_consistency("c", "1h")
    assert worst_ticks <= 0.5


def test_roll_plan_requires_two_confirm_days() -> None:
    oi_two_days = {
        ("DCE.c2505", 20261203): 1200,
        ("DCE.c2501", 20261203): 1000,
        ("DCE.c2505", 20261202): 1200,
        ("DCE.c2501", 20261202): 1000,
    }
    cfg = RollConfig(oi_ratio=1.1, confirm_days=2)
    plan = roll_plan(
        "c", 20261203, "DCE.c2501", "DCE.c2505", lambda c, d: oi_two_days.get((c, d)), 20261220, cfg,
        prev_day=lambda d: 20261202,
    )
    assert plan is not None and plan.forced is False and plan.new == "DCE.c2505"
    assert plan.execute_day == 20261204

    oi_one_day = {("DCE.c2505", 20261203): 1200, ("DCE.c2501", 20261203): 1000}
    plan2 = roll_plan(
        "c", 20261203, "DCE.c2501", "DCE.c2505", lambda c, d: oi_one_day.get((c, d)), 20261220, cfg,
        prev_day=lambda d: 20261202,
    )
    assert plan2 is None


def test_roll_plan_forced() -> None:
    cfg = RollConfig(oi_ratio=1.1, confirm_days=2)
    plan = roll_plan(
        "c", 20261220, "DCE.c2501", "DCE.c2505", lambda c, d: 1000, 20261220, cfg, prev_day=lambda d: d - 1
    )
    assert plan is not None and plan.forced is True and plan.new == "DCE.c2505"


def test_roll_plan_forced_uses_far_contract() -> None:
    cfg = RollConfig(oi_ratio=1.1, confirm_days=2)
    expiry = {"DCE.c2501": 20270115, "DCE.c2503": 20270315, "DCE.c2505": 20270515}
    oi = {"DCE.c2503": 900, "DCE.c2505": 300}
    plan = roll_plan(
        "c",
        20261220,
        "DCE.c2501",
        "DCE.c2501",
        lambda c, d: oi.get(c),
        20261220,
        cfg,
        prev_day=lambda d: d - 1,
        candidates=["DCE.c2501", "DCE.c2503", "DCE.c2505"],
        expiry=expiry.get,
    )
    assert plan is not None and plan.forced is True and plan.new == "DCE.c2503"


def test_roll_plan_none_when_main_unchanged() -> None:
    cfg = RollConfig(oi_ratio=1.1, confirm_days=2)
    assert roll_plan("c", 20261203, "DCE.c2501", "DCE.c2501", lambda c, d: 1000, 20261220, cfg) is None
