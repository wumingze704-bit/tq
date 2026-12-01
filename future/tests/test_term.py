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
