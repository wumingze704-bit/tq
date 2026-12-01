"""联网前 30 秒连通性预检：认证并收到 1 次行情更新，失败返回非 0 且不打印凭据。

规则页第六节第 4 条、K13（凭据只从环境变量取，不打印、不写文件）。
"""

from __future__ import annotations

import os
import sys
import time

BUDGET_SECONDS = 30.0
PROBE_SYMBOL = "KQ.m@SHFE.rb"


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
        first = quote.datetime
        while time.time() < deadline:
            api.wait_update(deadline=time.time() + 5)
            if quote.datetime and quote.datetime != first:
                print("net_preflight: ok")
                return 0
        print("net_preflight: 30 秒内未收到行情更新", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - 只报告类型，避免异常文本带出敏感信息
        print(f"net_preflight: 失败 {type(exc).__name__}", file=sys.stderr)
        return 1
    finally:
        api.close()


if __name__ == "__main__":
    raise SystemExit(main())
