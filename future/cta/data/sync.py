"""8000 根拉取、填充行剔除、重叠核对与增量拼接（DataSync）。

设计 §3.4 增量更新机制、§3.7 数据质量校验、§3.9 数据层接口。同一套拼接函数同时处理原始快照文件与
TqApi 返回的 DataFrame：本地 1H/1D 序列只保存已结算 K 线，`datetime=0` 填充行与 `close=NaN` 的无成交行
一律剔除（规则页 K4）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Mapping, Sequence

import numpy as np
import pandas as pd

from cta.clock import from_ns
from cta.data import bars as bars_module
from cta.data.store import BAR_COLUMNS, KlineStore
from cta.models import SyncReport

_OHLCV = ("open", "high", "low", "close", "volume")


def _empty_bars(columns: Sequence[str] = BAR_COLUMNS) -> pd.DataFrame:
    return pd.DataFrame({name: pd.Series(dtype="float64") for name in columns})


def sanitize_remote(remote: pd.DataFrame, *, drop_forming: bool = True) -> tuple[pd.DataFrame, int]:
    """剔除启动填充行、正在形成的 K 线（`iloc[-1]`）与 `close=NaN` 的无成交行（设计 §3.4 第 3 条）。

    返回 (清理后的 DataFrame, 剔除的 NaN 行数)。原始快照不含正在形成的 K 线，调用时传 `drop_forming=False`。
    """
    if remote is None or remote.empty:
        return _empty_bars(), 0
    frame = remote.copy()
    if "datetime" not in frame.columns:
        raise ValueError("远端 K 线缺少 datetime 列")
    frame["datetime"] = frame["datetime"].astype("int64")
    frame = frame[frame["datetime"] > 0]
    if drop_forming and len(frame) > 0:
        frame = frame.iloc[:-1]
    if "close" not in frame.columns:
        return frame.sort_values("datetime").reset_index(drop=True), 0
    keep = frame["close"].notna()
    dropped_nan = int((~keep).sum())
    frame = frame[keep]
    return frame.sort_values("datetime").reset_index(drop=True), dropped_nan


def merge_bars(
    local: pd.DataFrame,
    remote: pd.DataFrame,
    *,
    drop_forming: bool = True,
) -> tuple[pd.DataFrame, int, int, list[tuple[int, int]]]:
    """增量拼接（设计 §3.4 第 3–5 条）。

    返回 (合并后的 DataFrame, 剔除的 NaN 行数, 重叠不一致行数, 缺口列表)。缺口出现在"本地末根早于远端首根
    且无重叠"时，记录 (local.last, remote.first)；重叠不一致以远端为准。
    """
    remote_clean, dropped_nan = sanitize_remote(remote, drop_forming=drop_forming)
    if local is None or local.empty:
        return remote_clean.reset_index(drop=True), dropped_nan, 0, []
    local_frame = local.copy()
    local_frame["datetime"] = local_frame["datetime"].astype("int64")
    if remote_clean.empty:
        return local_frame.sort_values("datetime").reset_index(drop=True), dropped_nan, 0, []

    overlap = local_frame.merge(remote_clean, on="datetime", how="inner", suffixes=("_l", "_r"))
    gaps: list[tuple[int, int]] = []
    diff_rows = 0
    if overlap.empty and int(local_frame["datetime"].max()) < int(remote_clean["datetime"].min()):
        gaps.append((int(local_frame["datetime"].max()), int(remote_clean["datetime"].min())))
    elif not overlap.empty:
        for column in _OHLCV:
            left = overlap[f"{column}_l"].astype(float).to_numpy()
            right = overlap[f"{column}_r"].astype(float).to_numpy()
            diff_rows = max(diff_rows, int((~np.isclose(left, right, rtol=1e-9, atol=1e-9)).sum()))

    merged = pd.concat([local_frame, remote_clean], ignore_index=True)
    merged = merged.drop_duplicates("datetime", keep="last").sort_values("datetime").reset_index(drop=True)
    return merged, dropped_nan, diff_rows, gaps


def assign_trading_day(frame: pd.DataFrame, trading_day_of: Callable[[datetime], int]) -> pd.DataFrame:
    """按设计 §3.6 补齐 trading_day 列（K 线 datetime 为北京时间纳秒，规则页 K5）。"""
    if frame.empty:
        return frame
    out = frame.copy()
    stamps = [from_ns(int(value)) for value in out["datetime"].astype("int64")]
    out["trading_day"] = [int(trading_day_of(moment)) for moment in stamps]
    return out



def _columns_for(frame: pd.DataFrame) -> list[str]:
    columns = list(BAR_COLUMNS)
    for extra in ("contract", "adj"):
        if extra in frame.columns:
            columns.append(extra)
    return columns


def product_of(symbol: str) -> str:
    """`KQ.m@CZCE.FG` → `FG`；`CZCE.FG509` → `FG`（去掉交易所前缀与年月）。"""
    text = str(symbol)
    if "@" in text:
        text = text.split("@", 1)[1]
    _, _, code = text.partition(".")
    code = code or text
    letters = "".join(ch for ch in code if not ch.isdigit())
    return letters or code


@dataclass(frozen=True)
class SnapshotMerge:
    """原始快照并入本地库的结果（设计 §3.4：同一文件以较新快照为准，差异计入数据报告）。"""

    merged: pd.DataFrame
    added_rows: int
    overlap_diff: int
    gaps: list[tuple[int, int]]


def merge_snapshot(local: pd.DataFrame, incoming: pd.DataFrame) -> SnapshotMerge:
    """把一个较新快照的同一序列并入本地库（设计 §3.4）。

    返回合并后的序列、新增行数、重叠不一致行数与缺口；重叠部分以 `incoming`（较新快照）为准。
    原始快照不含正在形成的 K 线，故不做 `iloc[-1]` 剔除。
    """
    merged, _dropped, diff_rows, gaps = merge_bars(local, incoming, drop_forming=False)
    before = 0 if local is None or local.empty else int(len(local))
    added = max(int(len(merged)) - before, 0)
    return SnapshotMerge(merged=merged, added_rows=added, overlap_diff=int(diff_rows), gaps=list(gaps))


@dataclass
class DataSync:
    """单序列增量同步（设计 §3.4、§3.9）：校验失败不写入并告警由调用方处理。"""

    store: KlineStore
    trading_day_of: Callable[[datetime], int]
    limit_pct: Mapping[str, float] | None = None
    sessions: Callable[[str], Sequence[tuple[datetime, datetime]]] | None = None

    def sync(
        self,
        symbol: str,
        period: str,
        remote: pd.DataFrame,
        *,
        drop_forming: bool = True,
        checks: bool = True,
    ) -> SyncReport:
        """把远端序列并入本地并原子落盘，返回 `SyncReport`。"""
        try:
            local = self.store.load(symbol, period)
            merged, dropped_nan, diff_rows, gaps = merge_bars(local, remote, drop_forming=drop_forming)
            if merged.empty:
                report = SyncReport(symbol, period, 0, 0, 0, dropped_nan, diff_rows, gaps, False, "远端与本地均无数据")
                self.store.record_sync(report)
                return report
            merged = assign_trading_day(merged, self.trading_day_of)
            merged = merged.loc[:, _columns_for(merged)]
            if checks:
                product = product_of(symbol)
                limit_pct = None if self.limit_pct is None else self.limit_pct.get(product)
                sessions = None if self.sessions is None else self.sessions(symbol)
                quality = bars_module.validate_bars(
                    merged,
                    is_adjusted=False,
                    limit_pct=None if limit_pct is None else float(limit_pct),
                    sessions=sessions,
                )
                if not quality.ok:
                    detail = "；".join(f"{i.rule}({i.detail})" for i in quality.issues if i.level == "reject")
                    report = SyncReport(
                        symbol,
                        period,
                        len(merged),
                        int(merged["datetime"].iloc[0]),
                        int(merged["datetime"].iloc[-1]),
                        dropped_nan,
                        diff_rows,
                        gaps,
                        False,
                        f"质量校验未通过：{detail}",
                    )
                    self.store.record_sync(report)
                    return report
            self.store.save_atomic(symbol, period, merged)
            report = SyncReport(
                symbol=symbol,
                period=period,
                rows=len(merged),
                first=int(merged["datetime"].iloc[0]),
                last=int(merged["datetime"].iloc[-1]),
                dropped_nan=dropped_nan,
                overlap_diff=diff_rows,
                gaps=gaps,
                ok=True,
                error=None,
            )
            self.store.record_sync(report)
            return report
        except Exception as exc:  # noqa: BLE001 - 同步失败必须如实记录
            report = SyncReport(symbol, period, 0, 0, 0, 0, 0, [], False, f"{type(exc).__name__}: {exc}")
            self.store.record_sync(report)
            return report

