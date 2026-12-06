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
    store.save_contracts(
        {"DCE.c2501": {"price_tick": 1.0}, "DCE.c2505": {"price_tick": 1.0}, "DCE.c2509": {"price_tick": 1.0}}
    )
    store.save_rolls("c", pd.DataFrame({"trading_day": [20261201, 20261204], "contract": ["DCE.c2501", "DCE.c2505"]}))
    # KQ.m 主连：只用于换月表与实时，价格故意与具体合约不同（20261203 = 104），用来验证信号序列不取它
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


def write_intraday(store: KlineStore, symbol: str, rows: list[tuple[int, str, float]]) -> None:
    """rows = (trading_day, "HH:MM", close)，volume 恒为 1；用于验证"同一根 1H"价差口径。"""
    frame = pd.DataFrame(
        [
            {
                "datetime": ns(f"{str(day)[:4]}-{str(day)[4:6]}-{str(day)[6:]} {clock}"),
                "trading_day": day,
                "open": close,
                "high": close,
                "low": close,
                "close": close,
                "volume": 1,
                "open_oi": 10,
                "close_oi": 10,
            }
            for day, clock, close in rows
        ]
    )
    store.save_atomic(symbol, "1h", frame)


def test_gap_prefers_same_1h_bar(tmp_path) -> None:
    """设计 §3.5 第 3 条：两合约都有成交的最近同一根 1H 的收盘价之差。"""
    store = KlineStore(tmp_path)
    store.save_contracts({"DCE.c2501": {"price_tick": 1.0}, "DCE.c2505": {"price_tick": 1.0}})
    store.save_rolls(
        "c", pd.DataFrame({"trading_day": [20261201, 20261203], "contract": ["DCE.c2501", "DCE.c2505"]})
    )
    write_intraday(store, "DCE.c2501", [(20261202, "09:00", 100.0), (20261202, "10:00", 101.0)])
    write_intraday(store, "DCE.c2505", [(20261202, "09:00", 106.0), (20261202, "10:00", 107.0)])
    rollmap = RollMap(store)
    gap, fallback = rollmap.gap_between_detail("DCE.c2501", "DCE.c2505", 20261203)
    assert gap == pytest.approx(6.0)  # 最近同一根 10:00：107 − 101
    assert fallback is False
    assert rollmap.roll_gap_stats("c")["roll_gap_fallback"] == 0


def test_gap_ignores_bar_outside_lookback_window(tmp_path) -> None:
    """超出 d 之前 N 个交易日的同一根不算，回退到各自最后一根有成交 1H 并计入 roll_gap_fallback。"""
    store = KlineStore(tmp_path)
    store.save_contracts({"DCE.c2501": {"price_tick": 1.0}, "DCE.c2505": {"price_tick": 1.0}})
    store.save_rolls(
        "c", pd.DataFrame({"trading_day": [20261201, 20261210], "contract": ["DCE.c2501", "DCE.c2505"]})
    )
    # 很久以前的同一根（价差 20）放在窗口外；窗口内两合约没有同一根成交
    write_intraday(store, "DCE.c2501", [(20261101, "09:00", 100.0), (20261208, "09:00", 103.0)])
    write_intraday(store, "DCE.c2505", [(20261101, "09:00", 120.0), (20261208, "10:00", 108.0)])
    rollmap = RollMap(store)
    gap, fallback = rollmap.gap_between_detail("DCE.c2501", "DCE.c2505", 20261210, lookback=1)
    assert fallback is True
    assert gap == pytest.approx(108.0 - 103.0)  # 回退口径，不是窗口外那根的 20


def test_roll_gap_fallback_counted(store: KlineStore) -> None:
    """无同一根成交时回退，并计入数据报告的 roll_gap_fallback（设计 §3.10 第 7 条）。"""
    stats = RollMap(store).roll_gap_stats("c")
    assert stats["rolls"] == 1
    assert stats["roll_gap_fallback"] == 1



def test_adjusted_series(store: KlineStore) -> None:
    rollmap = RollMap(store)
    adjusted = rollmap.adjusted("c", "1h")
    # gap = close_c2505(20261203)=110 − close_c2501 最后一根有成交(20261202)=102 → 8；
    # 20261203 的 c2501 无成交（volume=0）被剔除，该日无信号行
    assert list(adjusted["close"]) == pytest.approx([108.0, 110.0, 112.0])
    assert list(adjusted["adj"]) == pytest.approx([8.0, 8.0, 0.0])
    assert list(adjusted["contract"]) == ["DCE.c2501", "DCE.c2501", "DCE.c2505"]
    assert list(adjusted["open"]) == pytest.approx([108.0, 110.0, 112.0])


def test_spliced_uses_concrete_contract_prices(store: KlineStore) -> None:
    """信号序列的价格必须来自具体合约 1H（设计 §3.5 第 4 条），不得取 KQ.m 的收盘价。"""
    spliced = RollMap(store).spliced("c", "1h")
    assert list(spliced["close"]) == pytest.approx([100.0, 102.0, 112.0])
    assert list(spliced["contract"]) == ["DCE.c2501", "DCE.c2501", "DCE.c2505"]
    assert 104.0 not in set(spliced["close"])  # KQ.m 的 20261203 = 104 不在信号序列中


def test_spliced_drops_zero_volume_rows(store: KlineStore) -> None:
    """无成交行（volume=0）的收盘价是占位/陈旧价，不得进入信号序列（规则页 K4）。"""
    spliced = RollMap(store).spliced("c", "1h")
    assert 999.0 not in set(spliced["close"])
    assert int(spliced["volume"].min()) > 0


def test_splice_diagnostics_counts_dropped_zero_volume(store: KlineStore) -> None:
    diagnostics = RollMap(store).splice_diagnostics("c", "1h")
    assert diagnostics["dropped_zero_volume"] == 1
    assert diagnostics["rows_traded"] == 3
    assert diagnostics["day_counts"] == {20261201: 1, 20261202: 1, 20261204: 1}


def test_roll_alignment_detects_roll_table_lag(store: KlineStore) -> None:
    """KQ.m 在换月日仍等于旧合约价 → kq_match='old'（换月表比 KQ.m 晚一天，记录在数据报告中）。"""
    rollmap = RollMap(store)
    rollmap.store.save_rolls(
        "c", pd.DataFrame({"trading_day": [20261201, 20261204], "contract": ["DCE.c2501", "DCE.c2505"]})
    )
    write_series(
        store,
        "KQ.m@DCE.c",
        [(20261201, 100.0, 10), (20261202, 102.0, 10), (20261203, 104.0, 10), (20261204, 102.0, 10)],
    )
    # 换月日旧合约仍在成交（KQ.m 滞后一天时旧合约当日有价）
    write_series(
        store,
        "DCE.c2501",
        [(20261201, 100.0, 10), (20261202, 102.0, 10), (20261203, 999.0, 0), (20261204, 102.0, 10)],
    )
    alignment = rollmap.roll_alignment("c", "1h")
    assert len(alignment) == 1
    assert alignment[0]["trading_day"] == 20261204
    assert alignment[0]["old"] == "DCE.c2501" and alignment[0]["new"] == "DCE.c2505"
    assert alignment[0]["kq_match"] == "old"


def test_anchor_no_future(store: KlineStore) -> None:
    rollmap = RollMap(store)
    before = rollmap.adjusted("c", "1h", end=20261203)
    # E=20261203：换月（20261204）不在锚点内，只保留 c2501 有成交的行，adj 恒为 0
    assert list(before["adj"]) == pytest.approx([0.0, 0.0])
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


def test_roll_map_caches_contract_reads(store: KlineStore) -> None:
    """D-31 回归：换月价差与拼接共用合约缓存，不按每个换月重复读 CSV。"""
    calls = {"n": 0}
    original = store.load

    def counting(symbol, period, end=None):
        calls["n"] += 1
        return original(symbol, period, end=end)

    store.load = counting  # type: ignore[method-assign]
    rollmap = RollMap(store)
    first = rollmap.adjusted("c", "1h", end=20261204)
    after_first = calls["n"]
    assert after_first <= 3                     # 只有 c2501、c2505 两个合约各读一次
    second = rollmap.adjusted("c", "1h", end=20261204)
    assert calls["n"] == after_first            # 第二次完全命中缓存
    pd.testing.assert_frame_equal(first, second)


def test_series_cache_reused_across_ends(store: KlineStore) -> None:
    """D-59 回归：同一具体合约的 CSV 只读一次，`end` 只在切片处生效（设计 §3.5 第 8 条）。"""
    fresh = {end: RollMap(store).adjusted("c", "1h", end=end) for end in (20261203, 20261204)}
    reads: dict[str, int] = {}
    original = store.load

    def counting(symbol, period, end=None):
        reads[str(symbol)] = reads.get(str(symbol), 0) + 1
        return original(symbol, period, end=end)

    store.load = counting  # type: ignore[method-assign]
    rollmap = RollMap(store)
    first = rollmap.adjusted("c", "1h", end=20261203)
    second = rollmap.adjusted("c", "1h", end=20261204)
    third = rollmap.adjusted("c", "1h", end=20261204)
    # 不同 end 不得重读同一个具体合约（一次 wf 的 36 个 run 共用同一缓存）
    assert reads.get("DCE.c2501") == 1
    assert reads.get("DCE.c2505") == 1
    # 缓存只影响读取次数，不改变口径：与新建 RollMap 重算的结果逐列一致
    pd.testing.assert_frame_equal(first, fresh[20261203])
    pd.testing.assert_frame_equal(second, fresh[20261204])
    pd.testing.assert_frame_equal(second, third)


def test_spliced_end_is_slice_of_full_series(store: KlineStore) -> None:
    """`end` 只影响切片、不改变拼接口径（设计 §3.5 第 8 条；D-59）。"""
    full = RollMap(store).spliced("c", "1h")
    cut = RollMap(store).spliced("c", "1h", end=20261203)
    expected = full[full["trading_day"] <= 20261203].reset_index(drop=True)
    pd.testing.assert_frame_equal(cut, expected)
    assert int(cut["trading_day"].max()) == 20261202  # 20261203 只有无成交行（volume=0 已剔除）


def test_roll_gap_events_filtered_by_end(store: KlineStore) -> None:
    """换月价差与 end 无关（只看换月日之前的数据），但事件按 `trading_day ≤ end` 过滤。"""
    rollmap = RollMap(store)
    assert rollmap.roll_gap_events("c", end=20261203) == []
    events = rollmap.roll_gap_events("c", end=20261204)
    assert [event["trading_day"] for event in events] == [20261204]
    assert rollmap.roll_gap_events("c")[0]["gap"] == pytest.approx(events[0]["gap"])


def test_series_load_respects_read_end(store: KlineStore) -> None:
    """D-60 回归：RollMap 的原始 K 线读取截止在 `read_end`，不读越过 data_end 的行（§3.5 第 8 条、§7.3 S6）。"""
    observed = {"max": 0}
    original = store.load

    def counting(symbol, period, end=None):
        frame = original(symbol, period, end=end)
        if not frame.empty:
            observed["max"] = max(observed["max"], int(frame["trading_day"].max()))
        return frame

    store.load = counting  # type: ignore[method-assign]
    # c2501 的 CSV 含 20261203 行；read_end=20261202 时加载必须截到 20261202。
    rollmap = RollMap(store, read_end=20261202)
    frame = rollmap.adjusted("c", "1h", end=20261202)
    assert int(frame["trading_day"].max()) == 20261202
    assert observed["max"] <= 20261202

