"""联网前 30 秒连通性预检：认证并收到 1 次行情数据，失败返回非 0 且不打印凭据。

规则页第六节第 4 条、K13（凭据只从环境变量取，不打印、不写文件）。
非交易时段 `quote.datetime` 不变，故判据为「行情快照发生变化 或 K 线数据已到达」二者之一
（15:00–21:00 与 19:00–19:30 运维后同样适用；见 progress/reviews.md D-04）。
"""

from __future__ import annotations

import os
import sys
import time

BUDGET_SECONDS = 30.0
PROBE_SYMBOL = "KQ.m@SHFE.rb"
PROBE_DURATION = 3600
PROBE_LENGTH = 10


def data_ready(quote_changed: bool, kline_rows: int) -> str:
    """连通性结论：`quote` 表示行情快照有更新，`kline` 表示收到历史/实时 K 线数据。

    返回空字符串表示尚未收到任何数据（继续等待）。
    """
    if quote_changed:
        return "quote"
    if kline_rows > 0:
        return "kline"
    return ""


def settled_rows(klines) -> int:
    """已到位的 K 线行数（排除启动填充行与无成交的 close=NaN 行）。"""
    if klines is None or len(klines) == 0:
        return 0
    mask = (klines["datetime"] > 0) & klines["close"].notna()
    return int(mask.sum())


def main() -> int:
    user = os.environ.get("TQ_AUTH_USER", "")
    password = os.environ.get("TQ_AUTH_PASSWORD", "")
    if not user or not password:
        print("net_preflight: 缺少环境变量 TQ_AUTH_USER / TQ_AUTH_PASSWORD", file=sys.stderr)
        return 2
    from tqsdk import TqApi, TqAuth

    deadline = time.time() + BUDGET_SECONDS
    api = TqApi(auth=TqAuth(user, password))
    try:
        quote = api.get_quote(PROBE_SYMBOL)
        klines = api.get_kline_serial(PROBE_SYMBOL, PROBE_DURATION, data_length=PROBE_LENGTH)
        first = quote.datetime
        while time.time() < deadline:
            api.wait_update(deadline=min(deadline, time.time() + 5))
            changed = bool(quote.datetime) and quote.datetime != first
            reason = data_ready(changed, settled_rows(klines))
            if reason:
                print(f"net_preflight: ok ({reason})")
                return 0
        print("net_preflight: 30 秒内未收到行情数据", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - 只报告类型，避免异常文本带出敏感信息
        print(f"net_preflight: 失败 {type(exc).__name__}", file=sys.stderr)
        return 1
    finally:
        api.close()


if __name__ == "__main__":
    raise SystemExit(main())
