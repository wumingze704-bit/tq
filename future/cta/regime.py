"""日线方向判定（Regime）：UP / DOWN / FLAT 与 ADX 输出，按"交易日 d 的结果作用于 d 之后第一个交易日"对齐。

设计 §5.2 日线方向判定、§3.6 日线由复权 1H 合成且 d 日内不得使用未完成日线。
输入为日线（复权 1H 合成）的 high/low/close；θ 由调用方按策略尺度传入（设计 §5.3–§5.6）。
"""

from __future__ import annotations

from typing import Sequence

import numpy as np
import pandas as pd

from cta import indicators
from cta.config import RegimeCfg

UP = "UP"
DOWN = "DOWN"
FLAT = "FLAT"


def slope_series(high: object, low: object, close: object, cfg: RegimeCfg) -> pd.Series:
    """日线斜率：`slope[t] = (EMA_fast[t] − EMA_fast[t−L]) / ATR_d(atr_period)[t]`（设计 §5.2）。"""
    c = indicators._series(close)  # noqa: SLF001 - 复用统一的输入规范化
    fast = indicators.ema(c, cfg.ema_fast)
    atr = indicators.atr_wilder(high, low, close, cfg.atr_period)
    with np.errstate(divide="ignore", invalid="ignore"):
        slope = (fast - fast.shift(cfg.slope_lookback)) / atr
    return slope.where(atr > 0)


def regime_labels(slope: pd.Series, close: pd.Series, ema_slow: pd.Series, theta: float) -> pd.Series:
    """按 θ 给出 `UP` / `DOWN` / `FLAT`（设计 §5.2 三条判据）。

    指标不可用（预热不足、数据缺口）时返回 `None`，**不能记为 FLAT**：FLAT 是有效的横盘
    环境，D 与 `not_against` 会因此放行；缺失时策略必须保持 GATED。
    """
    valid = slope.notna() & ema_slow.notna() & close.notna()
    up = valid & (slope >= theta) & (close > ema_slow)
    down = valid & (slope <= -theta) & (close < ema_slow)
    labels = pd.Series([None] * len(close), index=close.index, dtype=object)
    labels[up] = UP
    labels[down] = DOWN
    labels[valid & ~up & ~down] = FLAT
    return labels


def regime_frame(bars: pd.DataFrame, cfg: RegimeCfg, thetas: Sequence[float]) -> pd.DataFrame:
    """计算日线 Regime 全部中间量（设计 §5.2）。

    返回列：`ema_fast`、`ema_slow`、`atr_d`、`adx_d`、`slope`，以及每个 θ 的 `regime_<θ>`。
    `bars` 需含 high/low/close 列，索引为交易日（YYYYMMDD）。
    """
    close = indicators._series(bars["close"])  # noqa: SLF001
    high = indicators._series(bars["high"])  # noqa: SLF001
    low = indicators._series(bars["low"])  # noqa: SLF001
    out = pd.DataFrame(index=close.index)
    out["ema_fast"] = indicators.ema(close, cfg.ema_fast)
    out["ema_slow"] = indicators.ema(close, cfg.ema_slow)
    out["atr_d"] = indicators.atr_wilder(high, low, close, cfg.atr_period)
    out["adx_d"] = indicators.adx(high, low, close, cfg.adx_period)
    out["slope"] = slope_series(high, low, close, cfg)
    for theta in thetas:
        out[f"regime_{theta}"] = regime_labels(out["slope"], close, out["ema_slow"], float(theta))
    return out


def align_to_next_trading_day(values: pd.Series, trading_days: Sequence[int]) -> pd.Series:
    """把交易日 d 的结果平移到 d 之后第一个交易日（设计 §3.6、§5.2）。

    `values` 的索引为交易日整数；`trading_days` 为升序交易日列表（含跨周末与节假日）。最后一个交易日
    没有后续交易日，结果中不出现。
    """
    ordered = [int(day) for day in trading_days]
    position = {day: i for i, day in enumerate(ordered)}
    mapping: dict[int, object] = {}
    for day, value in values.items():
        index = position.get(int(day))
        if index is None or index + 1 >= len(ordered):
            continue
        mapping[ordered[index + 1]] = value
    out = pd.Series(mapping, dtype=object)
    out.index.name = "trading_day"
    return out.sort_index()


def regime_for_day(updated: pd.DataFrame, thetas: Sequence[float], trading_day: int) -> dict[str, str | None]:
    """取某个交易日生效的方向：值为该交易日之前最近一个交易日的日终结果（只用已完成日线）。

    `updated` 的索引为日线交易日；不早于 `trading_day` 的行一律不参与（设计 §3.6）。
    """
    out: dict[str, str | None] = {}
    usable = updated[updated.index.astype("int64") < int(trading_day)]
    for theta in thetas:
        column = f"regime_{theta}"
        out[column] = None if usable.empty else str(usable[column].to_numpy()[-1])
    return out

