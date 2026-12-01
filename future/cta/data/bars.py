"""H4 时段线合成、1H → 1D 合成与数据质量校验（设计 §3.6、§3.7、§3.9）。

H4 与 1D 一律由复权 1H 按交易日合成（设计 §3.6）：`open` 首根、`high`/`low` 极值、`close` 末根、
`volume` 求和、`close_oi` 末根、`contract` 末根；不单独存储。质量校验按 §3.7 表格逐条执行，
复权序列不做"价格 > 0"检查（§3.5 第 9 条）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time
from typing import Callable, Sequence

import numpy as np
import pandas as pd

from cta.clock import from_ns
from cta.clock import h4_group as window_group
from cta.clock import to_ns

#: H4 三段分组名（设计 §3.6：夜盘段 / 上午段 / 下午段）。
H4_NAMES: tuple[str, ...] = ("night", "morning", "afternoon")

_AGG: dict[str, str] = {
    "datetime": "first",
    "open": "first",
    "high": "max",
    "low": "min",
    "close": "last",
    "volume": "sum",
    "open_oi": "first",
    "close_oi": "last",
}


def session_group(start: datetime, hours: object) -> int | None:
    """按 `quote.trading_time` 分组（实盘口径）：

    起点落在夜盘时段 → 0（夜盘段）；日盘上午（12:00 之前）→ 1；日盘下午 → 2；其余 None。
    """
    clock = start.time()
    for span in getattr(hours, "night", ()):
        if span.end <= span.start:  # 跨午夜，如 21:00–02:30
            if clock >= span.start or clock < span.end:
                return 0
        elif span.start <= clock < span.end:
            return 0
    for span in getattr(hours, "day", ()):
        if span.start <= clock < span.end:
            return 1 if clock < time(12, 0) else 2
    return None


def _aggregate(frame: pd.DataFrame, keys: Sequence[str]) -> pd.DataFrame:
    agg = dict(_AGG)
    if "contract" in frame.columns:
        agg["contract"] = "last"
    out = frame.groupby(list(keys), sort=True).agg(agg).reset_index()
    for col in ("volume", "open_oi", "close_oi"):
        out[col] = out[col].astype("int64")
    return out.sort_values("datetime").reset_index(drop=True)


def resample_h4(
    bars: pd.DataFrame,
    group_of: Callable[[datetime], int | None] | None = None,
) -> pd.DataFrame:
    """1H → H4 时段线（设计 §3.6）。

    默认使用数据驱动分组（按 21:00–03:00 / 09:00–11:30 / 13:30–15:00 时间窗，不依赖当前 `trading_time`），
    也可传入基于 `quote.trading_time` 的分组函数。起点不落在任何时段的行被剔除。
    """
    if bars.empty:
        return bars.copy()
    group_fn = group_of or window_group
    frame = bars.copy()
    stamps = [from_ns(int(value)) for value in frame["datetime"].astype("int64")]
    frame["h4_group"] = [group_fn(moment) for moment in stamps]
    frame = frame[frame["h4_group"].notna()]
    if frame.empty:
        return bars.iloc[0:0].copy()
    frame["h4_group"] = frame["h4_group"].astype(int)
    out = _aggregate(frame, ["trading_day", "h4_group"])
    out = out.drop(columns=["h4_group"])
    out.insert(1, "period", "h4")
    return out


def resample_1d(bars: pd.DataFrame) -> pd.DataFrame:
    """1H → 1D（设计 §3.6）：按交易日合成，`datetime` 取该交易日 00:00（北京时间纳秒，与 TqSdk 日线口径一致）。"""
    if bars.empty:
        return bars.copy()
    out = _aggregate(bars, ["trading_day"])
    stamps = [
        to_ns(datetime(int(day) // 10000, (int(day) // 100) % 100, int(day) % 100))
        for day in out["trading_day"].astype("int64")
    ]
    body = out.drop(columns=["datetime"])
    body.insert(0, "datetime", stamps)
    columns = ["datetime", "trading_day", "open", "high", "low", "close", "volume", "open_oi", "close_oi"]
    if "contract" in body.columns:
        columns.append("contract")
    return body.loc[:, columns].sort_values("datetime").reset_index(drop=True)



@dataclass(frozen=True)
class QualityIssue:
    """一条质量问题（设计 §3.7）。`level` 为 reject（拒绝写入）、drop（剔除）或 mark（标记）。"""

    rule: str
    level: str
    rows: tuple[int, ...] = ()
    detail: str = ""


@dataclass(frozen=True)
class QualityReport:
    ok: bool
    checked_rows: int
    issues: tuple[QualityIssue, ...] = ()

    def by_rule(self, rule: str) -> tuple[int, ...]:
        rows: list[int] = []
        for issue in self.issues:
            if issue.rule == rule:
                rows.extend(issue.rows)
        return tuple(rows)

    @property
    def rejected(self) -> bool:
        return any(issue.level == "reject" for issue in self.issues)


def validate_bars(
    bars: pd.DataFrame,
    *,
    is_adjusted: bool = False,
    limit_pct: float | None = None,
    sessions: Sequence[tuple[datetime, datetime]] | None = None,
    zero_volume_streak: int = 3,
) -> QualityReport:
    """按设计 §3.7 校验 K 线序列。

    - 价格合法：`low ≤ open, close ≤ high`；原始序列价格 > 0（复权序列不检查，§3.5 第 9 条）→ reject
    - 时间单调：`datetime` 严格递增，否则 reject（调用方去重排序后复检）
    - 时段合法：给定 `sessions` 时，起点不在交易时段内的行 → drop
    - 异常跳变：仅原始序列，单根相对前收 > `limit_pct × 1.2` → mark（当日禁止该品种开仓）
    - 零成交：连续 `zero_volume_streak` 根 `volume == 0` → mark（流动性异常）
    """
    issues: list[QualityIssue] = []
    if bars is None or bars.empty:
        return QualityReport(ok=True, checked_rows=0, issues=())
    frame = bars.reset_index(drop=True)
    rows = len(frame)

    bad_price = frame[
        (frame["low"] > frame["open"])
        | (frame["low"] > frame["close"])
        | (frame["high"] < frame["open"])
        | (frame["high"] < frame["close"])
    ]
    if not bad_price.empty:
        issues.append(
            QualityIssue("价格合法", "reject", tuple(int(i) for i in bad_price.index), "low/high 与 open/close 关系非法")
        )
    if not is_adjusted:
        non_positive = frame[(frame["low"] <= 0) | (frame["close"] <= 0)]
        if not non_positive.empty:
            issues.append(
                QualityIssue("价格合法", "reject", tuple(int(i) for i in non_positive.index), "原始序列价格必须 > 0")
            )

    stamps = frame["datetime"].astype("int64").to_numpy()
    if np.any(np.diff(stamps) <= 0):
        issues.append(QualityIssue("时间单调", "reject", (), "datetime 未严格递增"))

    if sessions:
        stamps_dt = [from_ns(int(value)) for value in stamps]
        outside = [
            index
            for index, moment in enumerate(stamps_dt)
            if not any(begin <= moment < end for begin, end in sessions)
        ]
        if outside:
            issues.append(QualityIssue("时段合法", "drop", tuple(outside), "K 线起点不在交易时段内"))

    if not is_adjusted and limit_pct is not None and not np.isnan(limit_pct):
        close = frame["close"].astype(float).to_numpy()
        with np.errstate(divide="ignore", invalid="ignore"):
            change = np.abs(close[1:] / close[:-1] - 1.0)
        spikes = [i + 1 for i, value in enumerate(change) if value > float(limit_pct) * 1.2]
        if spikes:
            issues.append(
                QualityIssue("异常跳变", "mark", tuple(spikes), f"单根涨跌幅 > limit_pct×1.2（{limit_pct}）")
            )

    volumes = frame["volume"].astype("float").to_numpy()
    streak = 0
    zero_rows: list[int] = []
    for index, value in enumerate(volumes):
        if value == 0:
            streak += 1
            if streak >= zero_volume_streak:
                zero_rows.extend(range(index - zero_volume_streak + 1, index + 1))
        else:
            streak = 0
    if zero_rows:
        issues.append(QualityIssue("零成交", "mark", tuple(sorted(set(zero_rows))), "连续无成交，标记流动性异常"))

    ok = not any(issue.level == "reject" for issue in issues)
    return QualityReport(ok=ok, checked_rows=rows, issues=tuple(issues))


def check_adjusted_consistency(
    adjusted: pd.DataFrame,
    real: pd.DataFrame,
    *,
    price_tick: float,
    tolerance_ticks: float = 0.5,
) -> float:
    """复权一致校验（设计 §3.5 第 7 条、§3.7）：逐行比较 `复权价 − adj` 与具体合约真实价。

    返回最大误差（跳）；超过 `tolerance_ticks`（0.5 跳）视为数据错误，调用方拒绝用于回测。
    """
    if adjusted.empty or real.empty or price_tick <= 0:
        return 0.0
    left = adjusted.loc[:, ["datetime", "close", "adj"]].copy()
    right = real.loc[:, ["datetime", "close"]].rename(columns={"close": "real_close"})
    merged = left.merge(right, on="datetime", how="inner")
    if merged.empty:
        return 0.0
    error = (merged["close"].astype(float) - merged["adj"].astype(float) - merged["real_close"].astype(float)).abs()
    return float(error.max() / price_tick)

