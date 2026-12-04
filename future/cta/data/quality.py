"""数据质量：可疑跳变标记（设计 01-data.md §3.7）。

口径：原始序列单根相对前收的涨跌幅 > max(`limit_pct` × 1.2, 截至前一交易日近
`jump_window_days` 个交易日单根涨跌幅的 `jump_quantile` 分位) → 标记可疑，当日禁止该品种开仓。
换月处的合约切换不计涨跌幅（两条不同合约的价格不可比）。本模块纯逻辑，不导入 tqsdk。
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

#: 计算分位所需的最少历史涨跌幅样本数；不足时只用涨跌停阈值。
MIN_RETURNS = 20


def bar_returns(frame: pd.DataFrame) -> pd.Series:
    """同一合约内单根涨跌幅 |close / prev_close − 1|；首根与换月处为 NaN。"""
    if frame.empty:
        return pd.Series(dtype=float)
    close = frame["close"].astype(float).reset_index(drop=True)
    contract = frame["contract"].astype(str).reset_index(drop=True)
    previous = close.shift(1)
    same = contract.eq(contract.shift(1))
    returns = (close / previous - 1.0).abs()
    usable = same & previous.gt(0.0) & returns.notna()
    return returns.where(usable)


def suspicious_jump_days(
    frame: pd.DataFrame,
    limit_pct: float | None,
    quantile: float,
    window_days: int,
    *,
    min_returns: int = MIN_RETURNS,
) -> set[int]:
    """返回可疑跳变的交易日集合（设计 01-data.md §3.7）。

    `frame` 为按时间升序的 1H 序列，需含 `close`、`contract`、`trading_day`。
    `limit_pct` 为 NaN 时只用历史分位项；历史样本不足 `min_returns` 时不判分位项。
    """
    if frame.empty:
        return set()
    returns = bar_returns(frame)
    days = frame["trading_day"].astype("int64").reset_index(drop=True)
    table = pd.DataFrame({"day": days, "ret": returns}).dropna()
    if table.empty:
        return set()
    day_values = table["day"].to_numpy(dtype="int64")
    values = table["ret"].to_numpy(dtype=float)
    unique_days, first_index = np.unique(day_values, return_index=True)
    peaks = np.maximum.reduceat(values, first_index)
    limit_term: float | None = None
    if limit_pct is not None and math.isfinite(float(limit_pct)):
        limit_term = float(limit_pct) * 1.2
    window = max(1, int(window_days))
    flagged: set[int] = set()
    for position, day in enumerate(unique_days):
        peak = float(peaks[position])
        if limit_term is not None and peak <= limit_term:
            continue  # 未超过涨跌停阈值：两项取 max 后必不可触发
        start = int(first_index[max(0, position - window)])
        end = int(first_index[position])
        if end - start < int(min_returns):
            continue  # 历史样本不足：无法判分位项
        threshold = float(np.quantile(values[start:end], float(quantile)))
        if limit_term is not None:
            threshold = max(threshold, limit_term)
        if peak > threshold:
            flagged.add(int(day))
    return flagged
