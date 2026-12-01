"""异常熔断：7 种熔断的触发与解除、ORDER_RATE 只计开仓。设计 §4.8。"""

from __future__ import annotations

from pathlib import Path

from cta.config import load_research
from cta.fuse import (
    DATA_STALE,
    DISCONNECTED,
    EXCEPTION,
    ORDER_RATE,
    ORDER_REJECT,
    POSITION_MISMATCH,
    PRICE_SPIKE,
    CircuitBreaker,
)

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")


def breaker() -> tuple[CircuitBreaker, list[tuple[str, str]]]:
    alerts: list[tuple[str, str]] = []
    fuse = CircuitBreaker(CFG, alert=lambda level, message: alerts.append((level, message)))
    return fuse, alerts


def active(fuse: CircuitBreaker, fuse_type: str) -> bool:
    """单品种熔断的键为 `TYPE:PRODUCT`，这里按类型前缀判断。"""
    return any(key == fuse_type or key.startswith(f"{fuse_type}:") for key in fuse.active_types())


def test_disconnected_triggers_after_30s_and_recovers_after_60s() -> None:
    fuse, alerts = breaker()
    fuse.on_update(1000.0)
    fuse.on_tick(1020.0)
    assert fuse.allow_open("FG") is True
    fuse.on_tick(1031.0)  # 31 秒无更新
    assert fuse.allow_open("FG") is False
    assert active(fuse, DISCONNECTED)
    fuse.on_update(1050.0)  # 断线后 19 秒，尚未满足 60 秒
    assert fuse.allow_open("FG") is False
    fuse.on_update(1092.0)  # 断线后 61 秒
    assert fuse.allow_open("FG") is True
    assert alerts and alerts[0][0] == "CRITICAL"


def test_disconnect_not_checked_outside_session() -> None:
    fuse, _ = breaker()
    fuse.on_update(1000.0)
    fuse.on_tick(2000.0, in_session=False)
    assert fuse.allow_open("FG") is True


def test_data_stale_is_per_product() -> None:
    fuse, _ = breaker()
    fuse.on_quote("FG", 1000.0)
    fuse.on_quote("MA", 1090.0)
    fuse.on_tick(1065.0)
    assert fuse.allow_open("FG") is False
    assert fuse.allow_open("MA") is True
    assert active(fuse, DATA_STALE)
    fuse.on_quote("FG", 1070.0)
    assert fuse.allow_open("FG") is True


def test_order_reject_blocks_next_day_clears() -> None:
    fuse, alerts = breaker()
    for _ in range(int(CFG.settings.fuse.reject_limit)):
        fuse.on_reject("FG")
    assert fuse.allow_open("FG") is False
    assert active(fuse, ORDER_REJECT)
    fuse.on_accept("FG")
    fuse.on_new_day(20261202)
    assert fuse.allow_open("FG") is True
    assert any("ORDER_REJECT" in message for _level, message in alerts)


def test_position_mismatch_blocks_globally_until_reconciled() -> None:
    fuse, _ = breaker()
    fuse.on_position_mismatch("FG 多 1 手")
    assert fuse.allow_open("FG") is False and fuse.allow_open("MA") is False
    assert active(fuse, POSITION_MISMATCH)
    fuse.on_reconcile_done()
    assert fuse.allow_open("MA") is True


def test_price_spike_blocks_this_and_next_bar() -> None:
    fuse, _ = breaker()
    # 振幅 100 > 4 × ATR(10)
    assert fuse.on_bar("FG", 1500.0, 1400.0, 10.0) is True
    assert fuse.allow_open("FG") is False
    assert active(fuse, PRICE_SPIKE)
    assert fuse.on_bar("FG", 1460.0, 1450.0, 10.0) is False  # 下一根仍禁止
    assert fuse.allow_open("FG") is False
    fuse.on_bar("FG", 1460.0, 1450.0, 10.0)  # 再下一根结束后解除
    assert fuse.allow_open("FG") is True


def test_price_spike_ignored_outside_session() -> None:
    fuse, _ = breaker()
    assert fuse.on_bar("FG", 1500.0, 1400.0, 10.0, in_session=False) is False
    assert fuse.allow_open("FG") is True


def test_order_rate_counts_open_orders_only() -> None:
    fuse, _ = breaker()
    for _ in range(int(CFG.settings.fuse.open_order_limit) + 1):
        fuse.on_order("FG", action="CLOSE")
        fuse.on_cancel("FG", action="CLOSE")
    assert fuse.allow_open("FG") is True  # 平仓与止损委托不计数
    for _ in range(int(CFG.settings.fuse.open_order_limit)):
        fuse.on_order("FG", action="OPEN")
    assert fuse.allow_open("FG") is True  # 恰好 20 次仍允许
    fuse.on_order("FG", action="OPEN")
    assert fuse.allow_open("FG") is False
    assert active(fuse, ORDER_RATE)
    fuse.on_new_day(20261202)
    assert fuse.allow_open("FG") is True


def test_order_rate_cancel_limit() -> None:
    fuse, _ = breaker()
    for _ in range(int(CFG.settings.fuse.open_cancel_limit)):
        fuse.on_cancel("FG", action="OPEN")
    assert fuse.allow_open("FG") is True
    fuse.on_cancel("FG", action="OPEN")
    assert fuse.allow_open("FG") is False
    assert active(fuse, ORDER_RATE)


def test_exception_fuse_and_restart_reconcile() -> None:
    fuse, _ = breaker()
    fuse.on_exception("主循环异常")
    assert fuse.exceptional is True
    assert fuse.allow_open("FG") is False
    assert active(fuse, EXCEPTION)
    fuse.on_restart_reconciled()
    assert fuse.exceptional is False and fuse.allow_open("FG") is True

