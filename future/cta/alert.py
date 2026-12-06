"""Webhook 告警：内存队列、独立发送线程、主备通道与去重。

设计 §6.4 Webhook 异常告警。

- `Dispatcher`：同步投递（主通道失败后切备用通道），每个通道指数退避重试 3 次；
  仍失败把失败事件写入 journal 的 `events`。同类型同品种 10 分钟内去重合并。
- `Alerter`：主循环只管入队（`send` 不阻塞），由独立线程消费队列；队列满时丢弃并返回 False。
- 通道由 URL 识别（企业微信 / 钉钉 / 飞书 / Telegram / 通用 JSON），URL 只能来自环境变量。
- `redact`：告警正文脱敏（凭据、资金账号、IP）；本模块不读取、不打印环境变量值。
"""

from __future__ import annotations

import queue
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

#: 告警级别（设计 §6.4）。
LEVELS = ("INFO", "WARN", "CRITICAL")
LEVEL_RANK = {level: index for index, level in enumerate(LEVELS)}

#: 同类型同品种去重窗口（设计 §6.4：10 分钟）。
DEDUPE_WINDOW_S = 600.0

#: 单次投递的指数退避（3 次重试，设计 §6.4）。
RETRY_DELAYS = (1.0, 2.0, 4.0)

Transport = Callable[[str, dict, float], None]

_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(password|passwd|secret|token|auth_pass|auth_user)\s*[=:]\s*\S+"), r"\1=***"),
    (re.compile(r"(?i)(account_id|account|资金账号|账号)\s*[=:]\s*\S+"), r"\1=***"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"), "***"),
)


def redact(text: str) -> str:
    """告警正文脱敏：凭据、资金账号、IP 一律替换为 `***`（设计 §6.4）。"""

    masked = str(text)
    for pattern, replacement in _REDACTIONS:
        masked = pattern.sub(replacement, masked)
    return masked


def detect_channel(url: str) -> str:
    """按 URL 主机识别通道类型。"""

    lowered = str(url).lower()
    if "qyapi.weixin.qq.com" in lowered:
        return "wecom"
    if "oapi.dingtalk.com" in lowered:
        return "dingtalk"
    if "feishu.cn" in lowered or "larksuite.com" in lowered:
        return "feishu"
    if "api.telegram.org" in lowered:
        return "telegram"
    return "generic"


def build_payload(url: str, alert: "Alert") -> dict:
    """按通道类型构造请求体（正文已脱敏）。"""

    text = redact(alert.text)
    channel = detect_channel(url)
    if channel in ("wecom", "dingtalk"):
        return {"msgtype": "text", "text": {"content": text}}
    if channel == "feishu":
        return {"msg_type": "text", "content": {"text": text}}
    if channel == "telegram":
        # chat_id 由 URL 的查询参数提供（环境变量值不落盘、不打印）
        return {"text": text}
    return {
        "level": alert.level,
        "event": alert.event,
        "product": alert.product,
        "text": text,
        "time": alert.time,
    }


@dataclass(frozen=True)
class Alert:
    """一条告警（`level` 见 `LEVELS`，`event` 为事件类型）。"""

    level: str
    event: str
    text: str
    product: str = ""
    time: float = field(default_factory=time.time)

def _default_transport(url: str, payload: dict, timeout: float) -> None:
    import requests  # 延迟导入：离线路径不加载网络栈

    response = requests.post(url, json=payload, timeout=timeout)
    response.raise_for_status()


class Dispatcher:
    """同步投递：主备通道 + 指数退避 + 去重（设计 §6.4）。"""

    def __init__(
        self,
        urls: str | list[str] | tuple[str, ...] | None,
        *,
        transport: Transport | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        dedupe_window: float = DEDUPE_WINDOW_S,
        retry_delays: tuple[float, ...] = RETRY_DELAYS,
        timeout: float = 10.0,
        journal: object | None = None,
    ) -> None:
        if urls is None:
            self.urls: tuple[str, ...] = ()
        elif isinstance(urls, str):
            self.urls = tuple(part.strip() for part in urls.split(",") if part.strip())
        else:
            self.urls = tuple(str(url) for url in urls if str(url).strip())
        self.transport: Transport = transport or _default_transport
        self.clock = clock
        self.sleep = sleep
        self.dedupe_window = float(dedupe_window)
        self.retry_delays = tuple(float(delay) for delay in retry_delays)
        self.timeout = float(timeout)
        self.journal = journal
        self._last_sent: dict[tuple[str, str], float] = {}

    def should_send(self, alert: Alert, now: float | None = None) -> bool:
        """同类型同品种去重：窗口内已有同类告警则合并（返回 False）。"""

        current = self.clock() if now is None else now
        key = (alert.event, alert.product)
        last = self._last_sent.get(key)
        if last is not None and current - last < self.dedupe_window:
            return False
        self._last_sent[key] = current
        return True

    def deliver(self, alert: Alert) -> bool:
        """按顺序尝试主备通道；每个通道最多 1 + len(retry_delays) 次。"""

        if not self.urls:
            self._record_failure(alert, "未配置告警通道")
            return False
        for url in self.urls:
            payload = build_payload(url, alert)
            attempts = 1 + len(self.retry_delays)
            for index in range(attempts):
                try:
                    self.transport(url, payload, self.timeout)
                    return True
                except Exception as error:  # noqa: BLE001 - 投递失败必须降级，不能中断主循环
                    if index < len(self.retry_delays):
                        self.sleep(self.retry_delays[index])
                    else:
                        self._record_failure(alert, f"{type(error).__name__}: {error}")
        return False

    def send(self, level: str, event: str, text: str, *, product: str = "") -> bool:
        """去重后同步投递一条告警（`Alerter` 的工作线程调用同一入口）。"""

        if level not in LEVEL_RANK:
            raise ValueError(f"未知告警级别：{level}")
        alert = Alert(level=level, event=event, text=text, product=product, time=self.clock())
        if not self.should_send(alert):
            return False
        return self.deliver(alert)

    def _record_failure(self, alert: Alert, reason: str) -> None:
        if self.journal is None:
            return
        try:
            self.journal.append_event(
                time=int(alert.time * 1e9),
                level="WARN",
                type="ALERT_FAIL",
                detail={"event": alert.event, "product": alert.product, "reason": reason},
            )
        except Exception:  # noqa: BLE001 - 写流水失败不得影响主循环
            return

class Alerter:
    """主循环侧接口：`send` 只入队，由独立线程消费（设计 §6.4）。"""

    def __init__(
        self,
        dispatcher: Dispatcher,
        *,
        min_level: str = "INFO",
        queue_max: int = 1000,
    ) -> None:
        if min_level not in LEVEL_RANK:
            raise ValueError(f"未知告警级别：{min_level}")
        self.dispatcher = dispatcher
        self.min_level = min_level
        self._queue: queue.Queue[Alert | None] = queue.Queue(maxsize=int(queue_max))
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._worker, name="cta-alerter", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        if self._thread is None:
            return
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        self._thread.join(timeout=timeout)
        self._thread = None

    def send(self, level: str, event: str, text: str, *, product: str = "") -> bool:
        """非阻塞入队；低于 `min_level` 或队列已满时返回 False。"""

        if level not in LEVEL_RANK:
            raise ValueError(f"未知告警级别：{level}")
        if LEVEL_RANK[level] < LEVEL_RANK[self.min_level]:
            return False
        alert = Alert(level=level, event=event, text=text, product=product)
        try:
            self._queue.put_nowait(alert)
        except queue.Full:
            return False
        return True

    def drain(self) -> int:
        """同步消费队列（`--dry-run` 与测试用），返回处理条数。"""

        processed = 0
        while True:
            try:
                alert = self._queue.get_nowait()
            except queue.Empty:
                break
            if alert is None:
                continue
            self.dispatcher.send(alert.level, alert.event, alert.text, product=alert.product)
            processed += 1
        return processed

    def _worker(self) -> None:
        while True:
            alert = self._queue.get()
            if alert is None:
                return
            try:
                self.dispatcher.send(
                    alert.level, alert.event, alert.text, product=alert.product
                )
            except Exception:  # noqa: BLE001 - 投递异常不得终止发送线程
                continue


