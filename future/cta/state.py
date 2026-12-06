"""状态持久化与恢复：`state.json` 快照与 10 份滚动备份、`journal.sqlite` 流水。

设计 §6.3 本地状态持久化与恢复。

- `StateStore`：`state/state.json` 的原子写；每次写入前轮转 `state.json.N`（N = 1..10，最近 10 份）；
  读取时若主文件损坏，回退最近一份可解析的备份（§6.3「启动恢复流程」第 1 步）。
- `Journal`：`state/journal.sqlite` 的 8 张流水表与追加接口（signals、orders、trades、round_trips、
  equity_daily、cashflows、events、shadow_trades）。事件发生时追加，不写 state.json。
- `write_downtime`：把离线区间写入 events（type = `DOWNTIME`），供 §7.6 信号一致率剔除。

本模块纯逻辑，不导入 tqsdk；回测与实盘共用同一套流水结构。启动对账中的柜台比对由
`cta/app.py` 结合券商数据调用本模块的接口完成。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

STATE_FILE = "state.json"
JOURNAL_FILE = "journal.sqlite"
MAX_BACKUPS = 10

#: journal.sqlite 的表结构（设计 §6.3「journal.sqlite 表」）。
SCHEMA: dict[str, str] = {
    "signals": """
        CREATE TABLE IF NOT EXISTS signals (
            signal_id     TEXT PRIMARY KEY,
            strategy      TEXT    NOT NULL,
            scale         TEXT    NOT NULL,
            product       TEXT    NOT NULL,
            kind          TEXT    NOT NULL,
            direction     INTEGER NOT NULL,
            bar_datetime  INTEGER NOT NULL,
            ref_price     REAL    NOT NULL,
            stop_price    REAL,
            score         REAL,
            accepted      INTEGER NOT NULL,
            reject_reason TEXT    NOT NULL DEFAULT ''
        )""",
    "orders": """
        CREATE TABLE IF NOT EXISTS orders (
            order_id    TEXT PRIMARY KEY,
            intent_id   TEXT    NOT NULL,
            symbol      TEXT    NOT NULL,
            direction   INTEGER NOT NULL,
            offset      TEXT    NOT NULL,
            limit_price REAL    NOT NULL,
            status      TEXT    NOT NULL,
            attempts    INTEGER NOT NULL,
            created_at  INTEGER NOT NULL,
            finished_at INTEGER
        )""",
    "trades": """
        CREATE TABLE IF NOT EXISTS trades (
            trade_id   TEXT PRIMARY KEY,
            order_id   TEXT    NOT NULL,
            symbol     TEXT    NOT NULL,
            price      REAL    NOT NULL,
            volume     INTEGER NOT NULL,
            commission REAL    NOT NULL,
            trade_time INTEGER NOT NULL
        )""",
    "round_trips": """
        CREATE TABLE IF NOT EXISTS round_trips (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            product        TEXT    NOT NULL,
            strategy       TEXT    NOT NULL,
            scale          TEXT    NOT NULL,
            entry_time     INTEGER NOT NULL,
            entry_price    REAL    NOT NULL,
            exit_time      INTEGER NOT NULL,
            exit_price     REAL    NOT NULL,
            r_money        REAL    NOT NULL,
            pnl            REAL    NOT NULL,
            r_multiple     REAL    NOT NULL,
            mfe_r          REAL,
            mae_r          REAL,
            slippage_ticks REAL,
            exit_reason    TEXT    NOT NULL,
            bars_held      INTEGER NOT NULL
        )""",
    "equity_daily": """
        CREATE TABLE IF NOT EXISTS equity_daily (
            trading_day INTEGER PRIMARY KEY,
            balance     REAL NOT NULL,
            nav         REAL NOT NULL,
            units       REAL NOT NULL,
            peak_nav    REAL NOT NULL,
            dd          REAL NOT NULL,
            margin      REAL NOT NULL,
            positions   TEXT NOT NULL
        )""",
    "cashflows": """
        CREATE TABLE IF NOT EXISTS cashflows (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            trading_day INTEGER NOT NULL,
            deposit     REAL    NOT NULL,
            withdraw    REAL    NOT NULL,
            units_delta REAL    NOT NULL
        )""",
    "events": """
        CREATE TABLE IF NOT EXISTS events (
            id     INTEGER PRIMARY KEY AUTOINCREMENT,
            time   INTEGER NOT NULL,
            level  TEXT    NOT NULL,
            type   TEXT    NOT NULL,
            detail TEXT    NOT NULL DEFAULT ''
        )""",
    "shadow_trades": """
        CREATE TABLE IF NOT EXISTS shadow_trades (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            product      TEXT    NOT NULL,
            strategy     TEXT    NOT NULL,
            scale        TEXT    NOT NULL,
            kind         TEXT    NOT NULL,
            direction    INTEGER NOT NULL,
            bar_datetime INTEGER NOT NULL,
            ref_price    REAL    NOT NULL,
            reason       TEXT    NOT NULL DEFAULT ''
        )""",
}

#: events 的索引（按时间与类型查询；设计 §6.3）。
INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_events_time ON events(time)",
    "CREATE INDEX IF NOT EXISTS idx_events_type ON events(type, time)",
)

TABLES: tuple[str, ...] = tuple(SCHEMA)


class StateCorruptError(RuntimeError):
    """`state.json` 与全部备份均不可解析（设计 §6.3 第 1 步）。"""


@dataclass(frozen=True)
class Recovery:
    """一次读取的回退记录：`source` 为空表示无可用副本。"""

    source: str
    reason: str


def atomic_write_json(path: str | Path, payload: object) -> None:
    """原子写入 JSON：先写 `.tmp` 并 fsync，再 `os.replace` 覆盖（设计 §6.3「原子写」）。"""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise


def read_json(path: str | Path) -> object:
    """读取 JSON；文件不存在或不可解析时抛 `OSError` / `ValueError`。"""

    with open(Path(path), "r", encoding="utf-8") as handle:
        return json.load(handle)

class StateStore:
    """`state/state.json` 的原子写与 10 份滚动备份（设计 §6.3「存储」）。"""

    def __init__(self, state_dir: str | Path, *, max_backups: int = MAX_BACKUPS) -> None:
        self.root = Path(state_dir)
        self.max_backups = int(max_backups)
        self.last_recovery: Recovery | None = None

    @property
    def state_path(self) -> Path:
        return self.root / STATE_FILE

    @property
    def journal_path(self) -> Path:
        return self.root / JOURNAL_FILE

    def backup_path(self, index: int) -> Path:
        if not 1 <= index <= self.max_backups:
            raise ValueError(f"备份序号越界：{index}")
        return self.state_path.with_name(f"{self.state_path.name}.{index}")

    def backups(self) -> list[Path]:
        """现有备份，按 N 升序（1 为最近一份）。"""

        found = [self.backup_path(i) for i in range(1, self.max_backups + 1)]
        return [path for path in found if path.exists()]

    def rotate(self) -> None:
        """写入前轮转：`state.json` → `.1`，`.1` → `.2`，……，最旧一份丢弃。"""

        if not self.state_path.exists():
            return
        for index in range(self.max_backups - 1, 0, -1):
            source = self.backup_path(index)
            if source.exists():
                os.replace(source, self.backup_path(index + 1))
        os.replace(self.state_path, self.backup_path(1))

    def save(self, payload: dict) -> None:
        """先轮转再原子写入；`payload` 必须可 JSON 序列化（设计 §6.3）。"""

        if not isinstance(payload, dict):
            raise TypeError("state.json 顶层必须是对象")
        self.root.mkdir(parents=True, exist_ok=True)
        self.rotate()
        atomic_write_json(self.state_path, payload)

    def load(self) -> dict:
        """读取最新状态；主文件损坏时回退最近一份可解析备份（设计 §6.3 第 1 步）。

        主文件不存在（首次启动）返回空字典且不记 `last_recovery`；
        主文件与全部备份均不可解析时抛 `StateCorruptError`。
        """

        self.last_recovery = None
        if not self.state_path.exists():
            return {}
        try:
            data = read_json(self.state_path)
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            return data
        reason = "state.json 不可解析"
        for index in range(1, self.max_backups + 1):
            path = self.backup_path(index)
            if not path.exists():
                continue
            try:
                candidate = read_json(path)
            except (OSError, ValueError):
                continue
            if isinstance(candidate, dict):
                self.last_recovery = Recovery(str(path), reason)
                return candidate
        self.last_recovery = Recovery("", reason)
        raise StateCorruptError("state.json 与全部备份均不可解析")


class Journal:
    """`state/journal.sqlite` 流水追加（设计 §6.3「journal.sqlite 表」）。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), timeout=30.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._create_schema()

    # -- 生命周期 -----------------------------------------------------------
    def _create_schema(self) -> None:
        with self._lock, self._conn:
            for table in TABLES:
                self._conn.execute(SCHEMA[table])
            for statement in INDEXES:
                self._conn.execute(statement)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "Journal":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- 写入 ---------------------------------------------------------------
    def _execute(self, sql: str, params: tuple) -> None:
        with self._lock, self._conn:
            self._conn.execute(sql, params)

    def append_signal(
        self,
        *,
        signal_id: str,
        strategy: str,
        scale: str,
        product: str,
        kind: str,
        direction: int,
        bar_datetime: int,
        ref_price: float,
        stop_price: float | None = None,
        score: float | None = None,
        accepted: bool = True,
        reject_reason: str = "",
    ) -> None:
        """记录一条信号及其风控/组合判定结果（被拒信号同样入表）。"""

        self._execute(
            "INSERT OR REPLACE INTO signals VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                signal_id, strategy, scale, product, kind, int(direction), int(bar_datetime),
                float(ref_price), stop_price, score, int(bool(accepted)), reject_reason,
            ),
        )

    def append_order(
        self,
        *,
        order_id: str,
        intent_id: str,
        symbol: str,
        direction: int,
        offset: str,
        limit_price: float,
        status: str,
        attempts: int,
        created_at: int,
        finished_at: int | None = None,
    ) -> None:
        """记录一次报单（确定性 `order_id`，重启后按它查询而不重复报单）。"""

        self._execute(
            "INSERT OR REPLACE INTO orders VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                order_id, intent_id, symbol, int(direction), offset, float(limit_price),
                status, int(attempts), int(created_at), finished_at,
            ),
        )

    def update_order(
        self, *, order_id: str, status: str, attempts: int, finished_at: int | None = None
    ) -> None:
        """订单状态迁移：以 `volume_left` / `trade_records` 判定的结果写回。"""

        self._execute(
            "UPDATE orders SET status=?, attempts=?, finished_at=? WHERE order_id=?",
            (status, int(attempts), finished_at, order_id),
        )

    def append_trade(
        self,
        *,
        trade_id: str,
        order_id: str,
        symbol: str,
        price: float,
        volume: int,
        commission: float,
        trade_time: int,
    ) -> None:
        """记录一笔成交（来源 `order.trade_records`）。"""

        self._execute(
            "INSERT OR REPLACE INTO trades VALUES (?,?,?,?,?,?,?)",
            (trade_id, order_id, symbol, float(price), int(volume), float(commission), int(trade_time)),
        )

    def append_round_trip(
        self,
        *,
        product: str,
        strategy: str,
        scale: str,
        entry_time: int,
        entry_price: float,
        exit_time: int,
        exit_price: float,
        r_money: float,
        pnl: float,
        r_multiple: float,
        exit_reason: str,
        bars_held: int,
        mfe_r: float | None = None,
        mae_r: float | None = None,
        slippage_ticks: float | None = None,
    ) -> None:
        """记录一笔平仓回合（绩效与滑点归因的唯一来源）。"""

        self._execute(
            "INSERT INTO round_trips (product, strategy, scale, entry_time, entry_price, "
            "exit_time, exit_price, r_money, pnl, r_multiple, mfe_r, mae_r, slippage_ticks, "
            "exit_reason, bars_held) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                product, strategy, scale, int(entry_time), float(entry_price), int(exit_time),
                float(exit_price), float(r_money), float(pnl), float(r_multiple), mfe_r, mae_r,
                slippage_ticks, exit_reason, int(bars_held),
            ),
        )

    def append_equity_daily(
        self,
        *,
        trading_day: int,
        balance: float,
        nav: float,
        units: float,
        peak_nav: float,
        dd: float,
        margin: float,
        positions: object,
    ) -> None:
        """日终权益快照（`trading_day` 主键，同一天重写）。"""

        payload = positions if isinstance(positions, str) else json.dumps(positions, ensure_ascii=False)
        self._execute(
            "INSERT OR REPLACE INTO equity_daily VALUES (?,?,?,?,?,?,?,?)",
            (int(trading_day), float(balance), float(nav), float(units),
             float(peak_nav), float(dd), float(margin), payload),
        )

    def append_cashflow(
        self, *, trading_day: int, deposit: float = 0.0, withdraw: float = 0.0, units_delta: float = 0.0
    ) -> None:
        """出入金与净值单位变化（C1：每月定投按净值单位记账）。"""

        self._execute(
            "INSERT INTO cashflows (trading_day, deposit, withdraw, units_delta) VALUES (?,?,?,?)",
            (int(trading_day), float(deposit), float(withdraw), float(units_delta)),
        )

    def append_event(self, *, time: int, level: str, type: str, detail: object = "") -> None:
        """状态迁移、熔断、告警等事件；`detail` 为字符串或可 JSON 序列化对象。"""

        payload = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False, sort_keys=True)
        self._execute(
            "INSERT INTO events (time, level, type, detail) VALUES (?,?,?,?)",
            (int(time), level, type, payload),
        )

    def append_shadow_trade(
        self,
        *,
        product: str,
        strategy: str,
        scale: str,
        kind: str,
        direction: int,
        bar_datetime: int,
        ref_price: float,
        reason: str = "",
    ) -> None:
        """被拒或暂停期间的虚拟交易（§4.7、§7.10 P2）。"""

        self._execute(
            "INSERT INTO shadow_trades (product, strategy, scale, kind, direction, "
            "bar_datetime, ref_price, reason) VALUES (?,?,?,?,?,?,?,?)",
            (product, strategy, scale, kind, int(direction), int(bar_datetime), float(ref_price), reason),
        )

    # -- 查询（ctl status、测试与导出） -------------------------------------
    def dump_table(self, table: str) -> list[dict]:
        """按插入顺序返回整表；表名必须是设计 §6.3 列出的 8 张表之一。"""

        if table not in TABLES:
            raise ValueError(f"未知流水表：{table}")
        with self._lock:
            rows = self._conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
        return [dict(row) for row in rows]

    def count(self, table: str) -> int:
        if table not in TABLES:
            raise ValueError(f"未知流水表：{table}")
        with self._lock:
            row = self._conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
        return int(row["n"])


def write_downtime(journal: Journal, *, start_ns: int, end_ns: int, reason: str = "") -> None:
    """把离线区间（上次心跳至本次启动）写入 events（type = `DOWNTIME`，设计 §6.3 第 5 步）。"""

    seconds = max(0.0, (int(end_ns) - int(start_ns)) / 1e9)
    journal.append_event(
        time=int(end_ns),
        level="WARN",
        type="DOWNTIME",
        detail={"start": int(start_ns), "end": int(end_ns), "seconds": seconds, "reason": reason},
    )




