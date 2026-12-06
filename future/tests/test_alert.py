"""alert.py 的离线测试：脱敏、通道报文、退避、主备切换、去重、线程队列（设计 §6.4）。

全部使用假 transport，不连接网络。
"""

from __future__ import annotations

import json
import time

import pytest

from cta.alert import (
    Alerter,
    Alert,
    Dispatcher,
    build_payload,
    detect_channel,
    redact,
)
from cta.state import Journal


class FakeTransport:
    """按调用顺序记录 (url, payload, timeout)，并可指定前 N 次失败。"""

    def __init__(self, fail_times: int = 0) -> None:
        self.fail_times = fail_times
        self.calls: list[tuple[str, dict, float]] = []

    def __call__(self, url: str, payload: dict, timeout: float) -> None:
        self.calls.append((url, payload, timeout))
        if len(self.calls) <= self.fail_times:
            raise RuntimeError("boom")


class FakeClock:
    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_dispatcher(transport, clock=0.0, journal=None, **kwargs) -> Dispatcher:
    fixed = clock if callable(clock) else (lambda: clock)
    return Dispatcher(
        kwargs.pop("urls", "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=k"),
        transport=transport,
        clock=fixed,
        sleep=lambda _seconds: None,
        journal=journal,
        **kwargs,
    )


def test_redact_masks_credentials_account_and_ip() -> None:
    text = "登录失败 TQ_AUTH_PASSWORD=abc123 account_id=12345678 host=10.0.0.5 token: xyz"
    masked = redact(text)
    assert "abc123" not in masked
    assert "12345678" not in masked
    assert "10.0.0.5" not in masked
    assert "xyz" not in masked
    assert "***" in masked
    assert "登录失败" in masked


def test_detect_channel_by_url() -> None:
    assert detect_channel("https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=1") == "wecom"
    assert detect_channel("https://oapi.dingtalk.com/robot/send?access_token=1") == "dingtalk"
    assert detect_channel("https://open.feishu.cn/open-apis/bot/v2/hook/1") == "feishu"
    assert detect_channel("https://api.telegram.org/bot1/sendMessage?chat_id=2") == "telegram"
    assert detect_channel("https://example.com/hook") == "generic"


def test_build_payload_per_channel() -> None:
    alert = Alert(level="WARN", event="DISCONNECT", text="断线 password=abc", product="FG", time=5.0)
    wecom = build_payload("https://qyapi.weixin.qq.com/hook", alert)
    assert wecom["msgtype"] == "text"
    assert "abc" not in wecom["text"]["content"]
    feishu = build_payload("https://open.feishu.cn/hook", alert)
    assert feishu["msg_type"] == "text"
    telegram = build_payload("https://api.telegram.org/bot1/sendMessage", alert)
    assert set(telegram) == {"text"}
    generic = build_payload("https://example.com/hook", alert)
    assert generic["level"] == "WARN"
    assert generic["event"] == "DISCONNECT"
    assert generic["product"] == "FG"
    assert generic["time"] == 5.0

def test_dispatcher_retries_three_times_then_succeeds() -> None:
    transport = FakeTransport(fail_times=3)
    delays: list[float] = []
    dispatcher = Dispatcher(
        "https://example.com/hook",
        transport=transport,
        clock=lambda: 1.0,
        sleep=delays.append,
    )
    assert dispatcher.send("INFO", "OPEN", "开仓") is True
    assert len(transport.calls) == 4
    assert delays == [1.0, 2.0, 4.0]
    assert transport.calls[3][2] == 10.0


def test_dispatcher_switches_to_backup_channel(tmp_path) -> None:
    journal = Journal(tmp_path / "journal.sqlite")
    calls: list[str] = []

    def transport(url: str, payload: dict, timeout: float) -> None:
        calls.append(url)
        if "primary" in url:
            raise RuntimeError("primary down")

    dispatcher = Dispatcher(
        ["https://primary.example.com/hook", "https://backup.example.com/hook"],
        transport=transport,
        clock=lambda: 1.0,
        sleep=lambda _s: None,
        retry_delays=(0.5,),
        journal=journal,
    )
    try:
        assert dispatcher.send("CRITICAL", "STOP_FAIL", "止损无法成交") is True
        assert calls == ["https://primary.example.com/hook"] * 2 + ["https://backup.example.com/hook"]
        assert journal.count("events") == 1  # 主通道失败记一条 ALERT_FAIL
        assert journal.dump_table("events")[0]["type"] == "ALERT_FAIL"
    finally:
        journal.close()


def test_dispatcher_all_channels_fail_records_event(tmp_path) -> None:
    journal = Journal(tmp_path / "journal.sqlite")
    transport = FakeTransport(fail_times=99)
    dispatcher = Dispatcher(
        "https://example.com/hook", transport=transport, clock=lambda: 1.0,
        sleep=lambda _s: None, journal=journal,
    )
    try:
        assert dispatcher.send("WARN", "DATA_GAP", "数据缺口") is False
        assert len(transport.calls) == 4  # 1 次 + 3 次重试
        events = journal.dump_table("events")
        assert len(events) == 1
        detail = json.loads(events[0]["detail"])
        assert detail["event"] == "DATA_GAP"
        assert "boom" in detail["reason"]
    finally:
        journal.close()


def test_dispatcher_without_channels_returns_false(tmp_path) -> None:
    journal = Journal(tmp_path / "journal.sqlite")
    dispatcher = Dispatcher(None, transport=FakeTransport(), clock=lambda: 1.0, journal=journal)
    try:
        assert dispatcher.send("INFO", "OPEN", "开仓") is False
        assert journal.dump_table("events")[0]["detail"].count("未配置") == 1
    finally:
        journal.close()


def test_dedupe_same_event_and_product_within_window() -> None:
    clock = FakeClock()
    transport = FakeTransport()
    dispatcher = Dispatcher(
        "https://example.com/hook", transport=transport, clock=clock, sleep=lambda _s: None
    )
    assert dispatcher.send("WARN", "DISCONNECT", "断线", product="FG") is True
    clock.advance(599.0)
    assert dispatcher.send("WARN", "DISCONNECT", "断线", product="FG") is False
    assert dispatcher.send("WARN", "DISCONNECT", "断线", product="RB") is True
    clock.advance(2.0)
    assert dispatcher.send("WARN", "DISCONNECT", "断线", product="FG") is True
    assert len(transport.calls) == 3


def test_unknown_level_rejected() -> None:
    dispatcher = make_dispatcher(FakeTransport())
    with pytest.raises(ValueError):
        dispatcher.send("FATAL", "X", "y")


def test_alerter_min_level_and_queue_full() -> None:
    transport = FakeTransport()
    dispatcher = make_dispatcher(transport)
    alerter = Alerter(dispatcher, min_level="WARN", queue_max=1)
    assert alerter.send("INFO", "OPEN", "开仓") is False
    assert alerter.send("WARN", "GAP", "缺口") is True
    assert alerter.send("WARN", "GAP2", "缺口2") is False  # 队列已满，主循环不阻塞


def test_alerter_drain_delivers_queued_alerts() -> None:
    transport = FakeTransport()
    dispatcher = make_dispatcher(transport, clock=FakeClock())
    alerter = Alerter(dispatcher)
    assert alerter.send("INFO", "OPEN", "开仓", product="FG") is True
    assert alerter.send("CRITICAL", "STOP_FAIL", "止损无法成交", product="FG") is True
    assert alerter.drain() == 2
    assert len(transport.calls) == 2


def test_alerter_thread_delivers_and_stops() -> None:
    transport = FakeTransport()
    dispatcher = make_dispatcher(transport, clock=FakeClock())
    alerter = Alerter(dispatcher)
    alerter.start()
    try:
        assert alerter.send("INFO", "OPEN", "开仓", product="FG") is True
        deadline = time.time() + 3.0
        while time.time() < deadline and not transport.calls:
            time.sleep(0.01)
        assert len(transport.calls) == 1
    finally:
        alerter.stop(timeout=3.0)
    assert alerter._thread is None


def test_alerter_unknown_level_rejected() -> None:
    alerter = Alerter(make_dispatcher(FakeTransport()))
    with pytest.raises(ValueError):
        alerter.send("DEBUG", "X", "y")


