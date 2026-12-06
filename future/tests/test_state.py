"""state.py 的离线测试：state.json 原子写与轮转、损坏回退、journal 8 张表（设计 §6.3）。

全部使用 tmp_path，不连接网络与 TqSdk。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from cta.state import (
    MAX_BACKUPS,
    TABLES,
    Journal,
    StateCorruptError,
    StateStore,
    atomic_write_json,
    write_downtime,
)


# -- state.json ------------------------------------------------------------
def test_missing_state_returns_empty_without_recovery(tmp_path: Path) -> None:
    store = StateStore(tmp_path)
    assert store.load() == {}
    assert store.last_recovery is None


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    store = StateStore(tmp_path)
    payload = {"equity": 30000.5, "positions": {"FG": 1}, "nav": 1.0}
    store.save(payload)
    assert store.load() == payload
    assert store.last_recovery is None


def test_save_is_atomic_and_leaves_no_tmp_file(tmp_path: Path) -> None:
    store = StateStore(tmp_path)
    store.save({"n": 1})
    assert json.loads(store.state_path.read_text(encoding="utf-8")) == {"n": 1}
    assert list(tmp_path.glob("*.tmp")) == []


def test_save_rejects_non_object(tmp_path: Path) -> None:
    store = StateStore(tmp_path)
    with pytest.raises(TypeError):
        store.save([1, 2, 3])  # type: ignore[arg-type]


def test_atomic_write_json_cleans_tmp_on_failure(tmp_path: Path) -> None:
    target = tmp_path / "broken.json"
    with pytest.raises(TypeError):
        atomic_write_json(target, {"bad": object()})
    assert not target.exists()
    assert not target.with_name("broken.json.tmp").exists()


def test_rotation_keeps_ten_backups_and_drops_oldest(tmp_path: Path) -> None:
    store = StateStore(tmp_path)
    for number in range(1, MAX_BACKUPS + 3):
        store.save({"n": number})
    backups = store.backups()
    assert len(backups) == MAX_BACKUPS
    # 每次写入前轮转：.1 是上一次写入，.10 是十次之前
    assert json.loads(backups[0].read_text(encoding="utf-8"))["n"] == MAX_BACKUPS + 1
    assert json.loads(backups[-1].read_text(encoding="utf-8"))["n"] == 2
    assert store.load()["n"] == MAX_BACKUPS + 2
    assert not store.backup_path(MAX_BACKUPS).with_name("state.json.11").exists()


def test_backup_index_out_of_range_rejected(tmp_path: Path) -> None:
    store = StateStore(tmp_path)
    with pytest.raises(ValueError):
        store.backup_path(0)
    with pytest.raises(ValueError):
        store.backup_path(MAX_BACKUPS + 1)


def test_corrupt_primary_falls_back_to_newest_backup(tmp_path: Path) -> None:
    store = StateStore(tmp_path)
    store.save({"n": 1})
    store.save({"n": 2})
    store.state_path.write_text("{broken", encoding="utf-8")
    assert store.load() == {"n": 1}
    assert store.last_recovery is not None
    assert store.last_recovery.source.endswith("state.json.1")


def test_corrupt_backup_is_skipped(tmp_path: Path) -> None:
    store = StateStore(tmp_path)
    store.save({"n": 1})
    store.save({"n": 2})
    store.save({"n": 3})
    store.state_path.write_text("not json", encoding="utf-8")
    store.backup_path(1).write_text("also broken", encoding="utf-8")
    assert store.load() == {"n": 1}
    assert store.last_recovery is not None
    assert store.last_recovery.source.endswith("state.json.2")


def test_all_copies_corrupt_raises(tmp_path: Path) -> None:
    store = StateStore(tmp_path)
    store.save({"n": 1})
    store.save({"n": 2})
    store.state_path.write_text("x", encoding="utf-8")
    store.backup_path(1).write_text("y", encoding="utf-8")
    with pytest.raises(StateCorruptError):
        store.load()
    assert store.last_recovery is not None
    assert store.last_recovery.source == ""


def test_journal_path_is_inside_state_dir(tmp_path: Path) -> None:
    store = StateStore(tmp_path)
    assert store.journal_path == tmp_path / "journal.sqlite"

# -- journal.sqlite --------------------------------------------------------
DESIGN_COLUMNS = {
    "signals": [
        "signal_id", "strategy", "scale", "product", "kind", "direction",
        "bar_datetime", "ref_price", "stop_price", "score", "accepted", "reject_reason",
    ],
    "orders": [
        "order_id", "intent_id", "symbol", "direction", "offset",
        "limit_price", "status", "attempts", "created_at", "finished_at",
    ],
    "trades": ["trade_id", "order_id", "symbol", "price", "volume", "commission", "trade_time"],
    "equity_daily": [
        "trading_day", "balance", "nav", "units", "peak_nav", "dd", "margin", "positions",
    ],
    "cashflows": ["id", "trading_day", "deposit", "withdraw", "units_delta"],
    "events": ["id", "time", "level", "type", "detail"],
}


def test_journal_creates_all_design_tables(tmp_path: Path) -> None:
    assert set(TABLES) == {
        "signals", "orders", "trades", "round_trips",
        "equity_daily", "cashflows", "events", "shadow_trades",
    }
    journal = Journal(tmp_path / "journal.sqlite")
    try:
        for table in TABLES:
            assert journal.count(table) == 0
    finally:
        journal.close()


def test_journal_columns_match_design(tmp_path: Path) -> None:
    path = tmp_path / "journal.sqlite"
    Journal(path).close()
    conn = sqlite3.connect(path)
    try:
        columns = {
            table: [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
            for table in TABLES
        }
    finally:
        conn.close()
    for table, expected in DESIGN_COLUMNS.items():
        assert columns[table] == expected, table
    assert columns["round_trips"][:9] == [
        "id", "product", "strategy", "scale", "entry_time",
        "entry_price", "exit_time", "exit_price", "r_money",
    ]
    assert {"mfe_r", "mae_r", "slippage_ticks", "exit_reason", "bars_held"} <= set(columns["round_trips"])
    assert columns["shadow_trades"][1:6] == ["product", "strategy", "scale", "kind", "direction"]

def test_journal_append_signal_and_order_lifecycle(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "journal.sqlite")
    try:
        journal.append_signal(
            signal_id="A:FG:1:1:ENTRY", strategy="A", scale="normal", product="FG",
            kind="ENTRY", direction=1, bar_datetime=1, ref_price=100.5,
            stop_price=98.0, score=0.7,
        )
        journal.append_signal(
            signal_id="B:FG:2:-1:ENTRY", strategy="B", scale="normal", product="FG",
            kind="ENTRY", direction=-1, bar_datetime=2, ref_price=99.0,
            stop_price=101.0, accepted=False, reject_reason="RISK:slot",
        )
        journal.append_order(
            order_id="abcdef123456-1", intent_id="A:FG:1:1:ENTRY", symbol="CZCE.FG509",
            direction=1, offset="OPEN", limit_price=100.6, status="SENT",
            attempts=1, created_at=10,
        )
        journal.update_order(order_id="abcdef123456-1", status="FILLED", attempts=1, finished_at=20)
        signals = journal.dump_table("signals")
        assert len(signals) == 2
        assert signals[1]["accepted"] == 0
        assert signals[1]["reject_reason"] == "RISK:slot"
        orders = journal.dump_table("orders")
        assert orders[0]["status"] == "FILLED"
        assert orders[0]["finished_at"] == 20
    finally:
        journal.close()


def test_journal_trade_round_trip_equity_and_cashflow_persist(tmp_path: Path) -> None:
    path = tmp_path / "journal.sqlite"
    journal = Journal(path)
    try:
        journal.append_trade(
            trade_id="T1", order_id="abcdef123456-1", symbol="CZCE.FG509",
            price=100.6, volume=1, commission=1.2, trade_time=100,
        )
        journal.append_round_trip(
            product="FG", strategy="A", scale="normal", entry_time=10, entry_price=100.6,
            exit_time=200, exit_price=104.0, r_money=120.0, pnl=330.0, r_multiple=2.75,
            exit_reason="TRAIL", bars_held=7, mfe_r=3.1, mae_r=-0.4, slippage_ticks=1.0,
        )
        journal.append_equity_daily(
            trading_day=20261204, balance=30330.0, nav=1.011, units=30000.0,
            peak_nav=1.011, dd=0.0, margin=2100.0,
            positions=[{"product": "FG", "direction": 1}],
        )
        journal.append_cashflow(trading_day=20261204, deposit=1000.0, units_delta=991.13)
    finally:
        journal.close()

    reopened = Journal(path)
    try:
        assert reopened.count("trades") == 1
        assert reopened.dump_table("round_trips")[0]["r_multiple"] == pytest.approx(2.75)
        equity = reopened.dump_table("equity_daily")[0]
        assert equity["trading_day"] == 20261204
        assert json.loads(equity["positions"]) == [{"product": "FG", "direction": 1}]
        assert reopened.dump_table("cashflows")[0]["units_delta"] == pytest.approx(991.13)
    finally:
        reopened.close()

def test_event_detail_is_json_and_downtime_written(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "journal.sqlite")
    try:
        journal.append_event(time=1, level="INFO", type="OPEN", detail={"product": "FG"})
        write_downtime(journal, start_ns=0, end_ns=90_000_000_000, reason="power")
        events = journal.dump_table("events")
        assert json.loads(events[0]["detail"]) == {"product": "FG"}
        downtime = events[1]
        assert downtime["type"] == "DOWNTIME"
        assert downtime["level"] == "WARN"
        assert json.loads(downtime["detail"])["seconds"] == pytest.approx(90.0)
    finally:
        journal.close()


def test_shadow_trade_written(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "journal.sqlite")
    try:
        journal.append_shadow_trade(
            product="FG", strategy="A", scale="normal", kind="ENTRY",
            direction=1, bar_datetime=5, ref_price=100.0, reason="HALT_NEW",
        )
        row = journal.dump_table("shadow_trades")[0]
        assert row["product"] == "FG"
        assert row["reason"] == "HALT_NEW"
        assert journal.count("shadow_trades") == 1
    finally:
        journal.close()


def test_dump_table_rejects_unknown_table(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "journal.sqlite")
    try:
        with pytest.raises(ValueError):
            journal.dump_table("users")
        with pytest.raises(ValueError):
            journal.count("users")
    finally:
        journal.close()



