"""技术指标：SMA/EMA/Wilder ATR/Donchian/Keltner/Bollinger（含 BBW）/ADX/RSI/槽位归一量能。

设计 §3.6 槽位归一量能、§5.1 策略共用口径、§5.2 日线方向、§5.3–§5.6 各策略指标用法。
全部函数纯 numpy/pandas，只使用当前及以前的数据（无未来函数）；输入应为已结算 K 线，正在形成的 K 线
由调用方剔除（设计 §3.8）。窗口是否包含当前 K 线在每个函数的 docstring 中写明。
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _series(values: object, index: pd.Index | None = None) -> pd.Series:
    """把输入统一成 float64 Series，保留索引。"""
    if isinstance(values, pd.Series):
        return values.astype(float)
    array = np.asarray(values, dtype=float)
    return pd.Series(array, index=index if index is not None else pd.RangeIndex(array.size))


def sma(values: object, length: int) -> pd.Series:
    """简单移动平均：`SMA[t] = mean(x[t−n+1 … t])`，窗口含当前 K 线。"""
    return _series(values).rolling(window=length, min_periods=length).mean()


def ema(values: object, length: int) -> pd.Series:
    """指数移动平均：`ema[t] = α·x[t] + (1−α)·ema[t−1]`，`α = 2/(n+1)`，种子为第一根值；含当前 K 线。"""
    return _series(values).ewm(span=length, adjust=False, min_periods=length).mean()


def true_range(high: object, low: object, close: object) -> pd.Series:
    """真实波幅：`TR[0] = high−low`；其后 `max(high−low, |high−prev_close|, |low−prev_close|)`。"""
    h, l, c = _series(high), _series(low), _series(close)
    prev_close = c.shift(1)
    tr = pd.concat([h - l, (h - prev_close).abs(), (l - prev_close).abs()], axis=1).max(axis=1)
    tr.iloc[0] = (h - l).iloc[0]
    return tr


def atr_wilder(high: object, low: object, close: object, length: int = 20) -> pd.Series:
    """Wilder ATR（规则页 C5 的风险标尺，设计 §4.6）：前 `n` 根 TR 的均值作种子，其后
    `ATR[t] = (ATR[t−1]·(n−1) + TR[t]) / n`。含当前 K 线；不足 `n` 根为 NaN。"""
    tr = true_range(high, low, close).to_numpy(dtype=float)
    out = np.full(tr.size, np.nan, dtype=float)
    if tr.size >= length:
        out[length - 1] = float(np.mean(tr[:length]))
        for i in range(length, tr.size):
            out[i] = (out[i - 1] * (length - 1) + tr[i]) / length
    return pd.Series(out, index=_series(high).index)


def donchian(high: object, low: object, length: int) -> tuple[pd.Series, pd.Series, pd.Series]:
    """唐奇安通道：`upper = max(high[t−N … t−1])`、`lower = min(low[t−N … t−1])`、`mid = (upper+lower)/2`。
    窗口**不含**当前 K 线 t（设计 §5.3 第 3 条）。"""
    h, l = _series(high), _series(low)
    upper = h.shift(1).rolling(window=length, min_periods=length).max()
    lower = l.shift(1).rolling(window=length, min_periods=length).min()
    return upper, lower, (upper + lower) / 2.0


def keltner(
    high: object,
    low: object,
    close: object,
    length: int = 20,
    atr_length: int = 20,
    mult: float = 1.5,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """肯特纳通道：中轨为 `EMA(close, n)`，上下轨为 `中轨 ± mult × ATR(n)`，含当前 K 线。"""
    mid = ema(close, length)
    band = atr_wilder(high, low, close, atr_length) * mult
    return mid + band, mid, mid - band


def bollinger(close: object, length: int = 20, k: float = 2.0) -> tuple[pd.Series, pd.Series, pd.Series]:
    """布林带：`mid = SMA(close, n)`、`std = 总体标准差(ddof=0)`、`up/dn = mid ± k·std`，含当前 K 线（设计 §5.5）。"""
    c = _series(close)
    mid = c.rolling(window=length, min_periods=length).mean()
    std = c.rolling(window=length, min_periods=length).std(ddof=0)
    return mid + k * std, mid, mid - k * std


def bbw(upper: object, middle: object, lower: object, real_middle: object) -> pd.Series:
    """布林带宽度：`BBW = (up − dn) / (mid − adj)`，分母为真实价格（设计 §3.5 第 7 条、§5.5）；
    `real_middle` 传入真实价格口径的中轨（复权中轨 − adj）。分母 ≤ 0 记为 NaN。"""
    up, mid, low, real = _series(upper), _series(middle), _series(lower), _series(real_middle)
    width = up - low
    with np.errstate(divide="ignore", invalid="ignore"):
        out = width / real
    return out.where((real > 0) & width.notna())


def bbw_rank(value: object, length: int = 250) -> pd.Series:
    """BBW 滚动分位：`rank[t]` = 当前值在 `value[t−n+1 … t]` 中的分位（0~1，含当前）；不足 `n` 根为 NaN。"""
    series = _series(value)

    def _rank(window: np.ndarray) -> float:
        return float(np.mean(window <= window[-1]))

    return series.rolling(window=length, min_periods=length).apply(_rank, raw=True)


def adx(high: object, low: object, close: object, length: int = 14) -> pd.Series:
    """Wilder ADX（设计 §5.2、§5.4–§5.6）：+DM/−DM 与 TR 用 Wilder 平滑（`α = 1/n`），
    `DX = 100·|+DI − −DI| / (+DI + −DI)`，ADX 为 DX 的 Wilder 平滑。含当前 K 线；前 `2n−1` 根为 NaN。"""
    h, l, c = _series(high), _series(low), _series(close)
    up_move = h.diff()
    down_move = -l.diff()
    plus_dm = pd.Series(
        np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=h.index
    ).fillna(0.0)
    minus_dm = pd.Series(
        np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=h.index
    ).fillna(0.0)
    tr = true_range(h, l, c)
    alpha = 1.0 / length
    tr_s = tr.ewm(alpha=alpha, adjust=False).mean()
    plus_s = plus_dm.ewm(alpha=alpha, adjust=False).mean()
    minus_s = minus_dm.ewm(alpha=alpha, adjust=False).mean()
    with np.errstate(divide="ignore", invalid="ignore"):
        plus_di = 100.0 * plus_s / tr_s
        minus_di = 100.0 * minus_s / tr_s
        di_sum = plus_di + minus_di
        dx = (100.0 * (plus_di - minus_di).abs() / di_sum).where(di_sum > 0)
    out = dx.ewm(alpha=alpha, adjust=False).mean()
    out.iloc[: 2 * length - 1] = np.nan
    return out


def rsi(close: object, length: int = 14) -> pd.Series:
    """Wilder RSI（设计 §5.6）：涨幅/跌幅用 Wilder 平滑（种子为前 `n` 根均值），`RSI = 100·up/(up+dn)`。
    含当前 K 线；不足 `n+1` 根为 NaN；全程无涨跌时为 50，只有涨幅时为 100。"""
    c = _series(close)
    diff = c.diff()
    gains = diff.clip(lower=0.0).to_numpy(dtype=float)
    losses = (-diff).clip(lower=0.0).to_numpy(dtype=float)
    gains = np.nan_to_num(gains, nan=0.0)
    losses = np.nan_to_num(losses, nan=0.0)
    out = np.full(c.size, np.nan, dtype=float)
    if c.size > length:
        avg_gain = float(np.mean(gains[1 : length + 1]))
        avg_loss = float(np.mean(losses[1 : length + 1]))
        for i in range(length, c.size):
            if i > length:
                avg_gain = (avg_gain * (length - 1) + gains[i]) / length
                avg_loss = (avg_loss * (length - 1) + losses[i]) / length
            if avg_loss == 0.0 and avg_gain == 0.0:
                out[i] = 50.0
            elif avg_loss == 0.0:
                out[i] = 100.0
            else:
                out[i] = 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    return pd.Series(out, index=c.index)


def slot_key(datetime_ns: object) -> pd.Series:
    """K 线起点的"时:分"槽位键（设计 §3.6 槽位归一量能）；datetime 为北京时间纳秒。"""
    stamps = pd.to_datetime(_series(datetime_ns).astype("int64"), unit="ns")
    return stamps.dt.strftime("%H:%M")


def vol_ratio(
    volume: object,
    slot: object,
    trading_day: object,
    lookback_days: int = 20,
    min_samples: int = 10,
) -> pd.Series:
    """槽位归一量能（设计 §3.6）：`vol_ratio[t] = volume[t] / mean{同槽位、t 之前最近 20 个交易日的有成交量}`。

    样本取该槽位有成交（volume > 0）的行；样本少于 `min_samples`（10）时为 NaN（NaN 视为量能过滤不通过）。
    不含当日样本，因此无未来函数。
    """
    vol = _series(volume)
    frame = pd.DataFrame(
        {
            "volume": vol.to_numpy(dtype=float),
            "slot": pd.Series(slot).astype(str).to_numpy(),
            "trading_day": pd.Series(trading_day).astype("int64").to_numpy(),
        }
    )
    days = np.sort(frame["trading_day"].unique())
    day_pos = {int(day): i for i, day in enumerate(days)}
    samples = frame[frame["volume"] > 0]
    pivot = (
        samples.pivot_table(index="trading_day", columns="slot", values="volume", aggfunc="mean")
        .reindex(days)
        .sort_index(axis=1)
    )
    # 先 shift(1) 排除当日样本，再取最近 lookback_days 个交易日。
    shifted = pivot.shift(1)
    counts = shifted.rolling(window=lookback_days, min_periods=1).count()
    means = shifted.rolling(window=lookback_days, min_periods=1).mean()
    out = np.full(frame.shape[0], np.nan, dtype=float)
    for i in range(frame.shape[0]):
        slot_name = frame["slot"].iloc[i]
        if slot_name not in counts.columns:
            continue
        pos = day_pos[int(frame["trading_day"].iloc[i])]
        count = counts[slot_name].iloc[pos]
        if count >= min_samples:
            out[i] = float(frame["volume"].iloc[i]) / float(means[slot_name].iloc[pos])
    return pd.Series(out, index=vol.index)


