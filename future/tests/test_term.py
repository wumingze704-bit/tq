"""期限结构过滤 F：年化展期收益、次主力选取与流动性保护。设计 §5.8。"""

from __future__ import annotations

import pytest

from cta.config import TermCfg
from cta.data.term import (
    DAMP_FACTOR,
    annualized_roll_yield,
    decide,
    expiry_days,
    liquidity_ok,
    select_next_contract,
)


def test_annualized_roll_yield_sign_and_scale() -> None:
    # 主力 1100、次主力 1000、相隔 30 天 → 年化 100/1000 × 365/30
    ry = annualized_roll_yield(1100.0, 1000.0, 30)
    assert ry == pytest.approx(0.1 * 365.0 / 30.0)
    assert annualized_roll_yield(1000.0, 1100.0, 30) < 0
    assert annualized_roll_yield(1000.0, 0.0, 30) is None
    assert annualized_roll_yield(1000.0, 1000.0, 0) is None


def test_expiry_days() -> None:
    assert expiry_days(20261201, 20270101) == 31
    assert expiry_days(20270101, 20261201) == 31


def test_select_next_contract_prefers_later_expiry_and_oi() -> None:
    expiry = {"DCE.c2501": 20270115, "DCE.c2503": 20270315, "DCE.c2505": 20270515}
    oi = {"DCE.c2501": 100, "DCE.c2503": 500, "DCE.c2505": 400}
    picked = select_next_contract("DCE.c2501", list(expiry), expiry.get, oi.get)
    assert picked == "DCE.c2503"


def test_select_next_contract_none_when_no_later() -> None:
    expiry = {"DCE.c2501": 20270115}
    assert select_next_contract("DCE.c2501", ["DCE.c2501"], expiry.get, lambda c: 1) is None


def test_liquidity_protection() -> None:
    assert liquidity_ok(1000.0, 200.0, 0.10) is True
    assert liquidity_ok(1000.0, 50.0, 0.10) is False
    assert liquidity_ok(1000.0, 0.0, 0.10) is False
    assert liquidity_ok(None, 100.0, 0.10) is False


def test_decide_veto_and_damp() -> None:
    cfg = TermCfg(theta_ry=0.08, min_next_volume_ratio=0.10)
    short_veto = decide(-1, 0.2, "veto", cfg.theta_ry)
    assert short_veto.vetoed is True and short_veto.reason == "spot_premium_short"
    long_veto = decide(1, -0.2, "veto", cfg.theta_ry)
    assert long_veto.vetoed is True and long_veto.reason == "futures_premium_long"
    damp = decide(-1, 0.2, "damp", cfg.theta_ry)
    assert damp.vetoed is False and damp.score_factor == pytest.approx(DAMP_FACTOR)
    neutral = decide(-1, 0.01, "veto", cfg.theta_ry)
    assert neutral.vetoed is False and neutral.score_factor == 1.0
    off = decide(-1, 0.2, "off", cfg.theta_ry)
    assert off.vetoed is False and off.score_factor == 1.0


def test_decide_without_ry_passes() -> None:
    decision = decide(1, None, "veto", 0.08)
    assert decision.vetoed is False and decision.score_factor == 1.0


# ---------------------------------------------------------------------------
# 次主力与 next_main（设计 §3.2、§5.8、§3.10 第 4 条）
# ---------------------------------------------------------------------------
def _expiry_seconds(day: int) -> float:
    """到期日 YYYYMMDD（15:00 北京）→ contracts.json 口径的 Unix 秒。"""
    from datetime import datetime

    from cta.clock import to_ns

    moment = datetime(day // 10000, day // 100 % 100, day % 100, 15, 0)
    return to_ns(moment) / 1_000_000_000


def _write_daily(store: KlineStore, symbol: str, rows: list[tuple[int, float, float, float]]) -> None:
    """rows = (trading_day, close, volume, close_oi)，时间取该交易日 09:00。"""
    import pandas as pd

    from tests.fixtures.synth import ns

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
                "open_oi": close_oi,
                "close_oi": close_oi,
            }
            for day, close, volume, close_oi in rows
        ]
    )
    store.save_atomic(symbol, "1d", frame)


def _term_store(tmp_path) -> KlineStore:
    import pandas as pd

    from cta.data.store import KlineStore

    store = KlineStore(tmp_path)
    store.save_contracts(
        {
            "DCE.c2412": {"expire_datetime": _expiry_seconds(20261215)},  # 早于主力 → 不得入选
            "DCE.c2501": {"expire_datetime": _expiry_seconds(20270115)},
            "DCE.c2503": {"expire_datetime": _expiry_seconds(20270315)},
            "DCE.c2505": {"expire_datetime": _expiry_seconds(20270515)},
        }
    )
    store.save_rolls("c", pd.DataFrame({"trading_day": [20261201], "contract": ["DCE.c2501"]}))
    _write_daily(store, "DCE.c2412", [(20261202, 99.0, 10, 9000)])
    _write_daily(store, "DCE.c2501", [(20261201, 100.0, 10, 5000), (20261202, 101.0, 10, 4800)])
    _write_daily(store, "DCE.c2503", [(20261201, 110.0, 10, 1200), (20261202, 111.0, 10, 1300)])
    _write_daily(store, "DCE.c2505", [(20261201, 120.0, 10, 900), (20261202, 121.0, 10, 1000)])
    return store


def test_expiry_day_uses_beijing_date() -> None:
    from cta.data.term import expiry_day

    meta = {"DCE.c2501": {"expire_datetime": 1579071600.0}}  # 2020-01-15 15:00 北京
    assert expiry_day(meta, "DCE.c2501") == 20200115
    assert expiry_day({}, "DCE.c2501") is None
    assert expiry_day({"DCE.c2501": {"expire_datetime": None}}, "DCE.c2501") is None


def test_next_main_requires_later_expiry_and_largest_prev_oi(tmp_path) -> None:
    from cta.data.term import next_main

    store = _term_store(tmp_path)
    # c2412 的前一日 close_oi 最大但到期早于主力 → 排除；c2503 与 c2505 中 c2503 持仓量更大
    assert next_main("c", 20261203, store) == "DCE.c2503"
    # 主力显式传入时结果相同
    assert next_main("c", 20261203, store, main_contract="DCE.c2501") == "DCE.c2503"


def test_next_main_tie_breaks_by_later_expiry(tmp_path) -> None:
    from cta.data.term import next_main

    store = _term_store(tmp_path)
    _write_daily(store, "DCE.c2505", [(20261201, 120.0, 10, 1300), (20261202, 121.0, 10, 1300)])
    # 前一日 close_oi 相同 → 取到期更晚的 c2505
    assert next_main("c", 20261203, store) == "DCE.c2505"


def test_next_main_none_without_later_contract(tmp_path) -> None:
    from cta.data.term import next_main

    store = _term_store(tmp_path)
    assert next_main("c", 20261203, store, candidates=["DCE.c2501", "DCE.c2412"]) is None


def test_next_main_daily_uses_picked_contract_daily_bar(tmp_path) -> None:
    from cta.data.term import next_main_daily

    store = _term_store(tmp_path)
    _write_daily(
        store,
        "DCE.c2503",
        [
            (20261201, 110.0, 10, 1200),
            (20261202, 111.0, 10, 1300),
            (20261203, 112.5, 20, 1400),
            (20261204, 113.0, 21, 1450),
        ],
    )
    frame = next_main_daily("c", [20261203, 20261204], store)
    assert list(frame["trading_day"]) == [20261203, 20261204]
    assert set(frame["contract"]) == {"DCE.c2503"}
    assert list(frame["close"]) == pytest.approx([112.5, 113.0])
    assert list(frame["close_oi"]) == pytest.approx([1400.0, 1450.0])

