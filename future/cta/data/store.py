"""K 线 CSV 读写、原子替换与元数据维护（KlineStore）。

设计 §3.3 存储布局、§3.9 数据层接口。写入一律"临时文件 + os.replace"，任何时刻磁盘上只存在完整文件。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterable, Mapping

import pandas as pd

from cta.models import Bar, SyncReport

#: 设计 §3.3：K 线文件列顺序（复权文件另有 contract / adj 两列）。
BAR_COLUMNS: tuple[str, ...] = (
    "datetime",
    "trading_day",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "open_oi",
    "close_oi",
)
ADJUSTED_COLUMNS: tuple[str, ...] = BAR_COLUMNS + ("contract", "adj")

#: period → 子目录名（设计 §3.2：只存 1h / 1d，H4 不单独存储）。
PERIOD_DIRS: Mapping[str, str] = {"1h": "1h", "1d": "1d"}


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    _ensure_parent(path)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def atomic_write_text(path: Path, text: str) -> None:
    """以临时文件 + os.replace 原子写入文本（设计 §3.3）。"""
    _atomic_write_bytes(path, text.encode("utf-8"))


def empty_frame(columns: Iterable[str] = BAR_COLUMNS) -> pd.DataFrame:
    return pd.DataFrame({name: pd.Series(dtype="float64") for name in columns})


class KlineStore:
    """本地 K 线库（data/kline）、复权缓存（data/adjusted）、换月表（data/rolls）与元数据。"""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    # -- 路径 -----------------------------------------------------------------
    def kline_path(self, symbol: str, period: str) -> Path:
        try:
            sub = PERIOD_DIRS[period]
        except KeyError as exc:
            raise ValueError(f"不支持的周期 {period!r}，只允许 {sorted(PERIOD_DIRS)}") from exc
        return self.root / "kline" / sub / f"{symbol}.csv"

    def adjusted_path(self, product: str) -> Path:
        return self.root / "adjusted" / "1h" / f"{product}.csv"

    def rolls_path(self, product: str) -> Path:
        return self.root / "rolls" / f"{product}.csv"

    @property
    def contracts_path(self) -> Path:
        return self.root / "contracts.json"

    @property
    def calendar_path(self) -> Path:
        return self.root / "calendar.csv"

    @property
    def sync_state_path(self) -> Path:
        return self.root / "meta" / "sync_state.json"

    # -- K 线 ---------------------------------------------------------------
    def load(self, symbol: str, period: str, end: int | None = None) -> pd.DataFrame:
        """读取本地 K 线；`end` 为 YYYYMMDD，只返回 `trading_day ≤ end` 的行（设计 §3.9 研究边界）。"""
        path = self.kline_path(symbol, period)
        if not path.is_file():
            return empty_frame()
        frame = pd.read_csv(path, encoding="utf-8")
        if frame.empty:
            return empty_frame(list(frame.columns))
        frame["datetime"] = frame["datetime"].astype("int64")
        frame["trading_day"] = frame["trading_day"].astype("int64")
        frame = frame.sort_values("datetime").reset_index(drop=True)
        if end is not None:
            frame = frame[frame["trading_day"] <= int(end)].reset_index(drop=True)
        return frame

    def save_atomic(self, symbol: str, period: str, frame: pd.DataFrame) -> None:
        """整表原子替换（设计 §3.3）。"""
        columns = [name for name in ADJUSTED_COLUMNS if name in frame.columns]
        if not columns:
            columns = list(frame.columns)
        payload = frame.loc[:, columns].to_csv(index=False, lineterminator="\n")
        atomic_write_text(self.kline_path(symbol, period), payload)

    def append(self, symbol: str, period: str, bar: Bar) -> pd.DataFrame:
        """追加一根已结算 K 线；同一 datetime 覆盖旧行（设计 §3.8 迟到行情修订）。"""
        frame = self.load(symbol, period)
        row: dict[str, Any] = {
            "datetime": int(bar.datetime),
            "trading_day": int(bar.trading_day),
            "open": float(bar.open),
            "high": float(bar.high),
            "low": float(bar.low),
            "close": float(bar.close),
            "volume": int(bar.volume),
            "open_oi": int(bar.open_oi),
            "close_oi": int(bar.close_oi),
        }
        if "contract" in frame.columns:
            row["contract"] = bar.contract
        if "adj" in frame.columns:
            row["adj"] = 0.0
        merged = pd.concat([frame, pd.DataFrame([row])], ignore_index=True)
        merged = merged.drop_duplicates("datetime", keep="last").sort_values("datetime").reset_index(drop=True)
        self.save_atomic(symbol, period, merged)
        return merged


    # -- 复权缓存 -------------------------------------------------------------
    def save_adjusted(self, product: str, frame: pd.DataFrame) -> None:
        columns = [name for name in ADJUSTED_COLUMNS if name in frame.columns]
        payload = frame.loc[:, columns].to_csv(index=False, lineterminator="\n")
        atomic_write_text(self.adjusted_path(product), payload)

    def load_adjusted(self, product: str) -> pd.DataFrame:
        path = self.adjusted_path(product)
        if not path.is_file():
            return empty_frame(ADJUSTED_COLUMNS)
        return pd.read_csv(path, encoding="utf-8")

    # -- 换月表 ---------------------------------------------------------------
    def save_rolls(self, product: str, frame: pd.DataFrame) -> None:
        payload = frame.loc[:, ["trading_day", "contract"]].to_csv(index=False, lineterminator="\n")
        atomic_write_text(self.rolls_path(product), payload)

    def load_rolls(self, product: str) -> pd.DataFrame:
        empty = pd.DataFrame({"trading_day": pd.Series(dtype="int64"), "contract": pd.Series(dtype="object")})
        path = self.rolls_path(product)
        if not path.is_file():
            return empty
        frame = pd.read_csv(path, encoding="utf-8")
        if frame.empty:
            return empty
        frame["trading_day"] = frame["trading_day"].astype("int64")
        frame["contract"] = frame["contract"].astype(str)
        return (
            frame.sort_values("trading_day")
            .drop_duplicates("trading_day", keep="last")
            .reset_index(drop=True)
        )

    # -- 交易日历 -------------------------------------------------------------
    def save_calendar(self, frame: pd.DataFrame) -> None:
        payload = frame.loc[:, ["date", "trading"]].to_csv(index=False, lineterminator="\n")
        atomic_write_text(self.calendar_path, payload)

    def load_calendar(self) -> pd.DataFrame:
        path = self.calendar_path
        if not path.is_file():
            return pd.DataFrame({"date": pd.Series(dtype="object"), "trading": pd.Series(dtype="bool")})
        return pd.read_csv(path, encoding="utf-8")

    # -- JSON 元数据 ---------------------------------------------------------
    def load_contracts(self) -> dict[str, Any]:
        path = self.contracts_path
        if not path.is_file():
            return {}
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)

    def save_contracts(self, data: Mapping[str, Any]) -> None:
        atomic_write_text(self.contracts_path, json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))

    def load_sync_state(self) -> dict[str, Any]:
        path = self.sync_state_path
        if not path.is_file():
            return {}
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)

    def save_sync_state(self, data: Mapping[str, Any]) -> None:
        atomic_write_text(self.sync_state_path, json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))

    def record_sync(self, report: SyncReport, **extra: Any) -> None:
        """把一次同步结果写入 meta/sync_state.json（设计 §3.3、§3.4）。"""
        state = self.load_sync_state()
        entry: dict[str, Any] = {
            "symbol": report.symbol,
            "period": report.period,
            "rows": report.rows,
            "first": report.first,
            "last": report.last,
            "dropped_nan": report.dropped_nan,
            "overlap_diff": report.overlap_diff,
            "gaps": [list(gap) for gap in report.gaps],
            "ok": report.ok,
            "error": report.error,
        }
        entry.update(extra)
        state[f"{report.symbol}|{report.period}"] = entry
        self.save_sync_state(state)


