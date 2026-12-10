"""影子账本与恢复路径（设计 §4.7、§7.1、§7.3 S4）。

覆盖：HALT_NEW 期间影子账本按同一撮合规则开平仓、按 R 记账；HALT_NEW → CAUTION
的恢复时点由「冷却天数 + 影子累计 > 0R」共同决定；被风控拒绝的 ENTRY 在引擎中
写入影子账本。
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from backtest.costs import CostModel
from backtest.engine import BacktestEngine
from backtest.shadow import SHADOW_EXIT, SHADOW_STOP, ShadowLedger
from cta.broker.base import ContractSpec
from cta.clock import from_ns
from cta.config import load_research
from cta.data.store import KlineStore
from cta.guard import CAUTION, HALT_NEW, AccountGuard
from cta.models import Bar, Signal
from cta.strategies.base import Strategy, StrategyContext, entry_signal
from tests.fixtures.synth import ns

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
PRODUCT = "c"
SYMBOL = "DCE.c2701"
SLOTS = ("09:00", "10:00", "11:00", "13:30", "14:00")


def day_int(value: date) -> int:
    return value.year * 10000 + value.month * 100 + value.day


def trading_days(start: str = "2026-01-05", count: int = 12) -> list[date]:
    out: list[date] = []
    current = date.fromisoformat(start)
    while len(out) < count:
        if current.weekday() < 5:
            out.append(current)
        current += timedelta(days=1)
    return out


def bar(day: date, clock: str, *, open_: float, high: float, low: float, close: float) -> Bar:
    return Bar(
        product=PRODUCT,
        period="1h",
        datetime=ns(f"{day.isoformat()} {clock}"),
        trading_day=day_int(day),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=1000,
        open_oi=1000,
        close_oi=1000,
        contract=SYMBOL,
    )


def ledger() -> tuple[ShadowLedger, AccountGuard]:
    guard = AccountGuard(CFG, capital=30000.0)
    cost = CostModel(CFG.costs, "base", {})
    spec = ContractSpec(SYMBOL, 1.0, 10.0)
    return ShadowLedger(CFG, cost, guard, lambda symbol: spec), guard


def halt_guard(guard: AccountGuard) -> None:
    """把账户推进 HALT_NEW（回撤 ≥ 12%）。"""
    guard.on_equity(25500.0)
    assert guard.state == HALT_NEW


def test_shadow_entry_and_stop_records_r() -> None:
    """影子开仓在下一根开盘成交、入场根起检查止损，按 R 记账并回写 HALT_NEW 累计（设计 §4.7）。"""
    book, guard = ledger()
    halt_guard(guard)
    day = trading_days()[0]
    assert book.submit(
        strategy="SC",
        product=PRODUCT,
        symbol=SYMBOL,
        direction=1,
        ref_price=3001.0,
        stop_dist=20.0,
        atr=10.0,
        bar_datetime=ns(f"{day.isoformat()} 09:00"),
        reason="REJECT_RISK:PER_LOT_MARGIN",
    )
    # 09:00 收盘信号 → 10:00 开盘成交（禁止同根，设计 §7.1）
    entry = bar(day, "10:00", open_=3000.0, high=3005.0, low=2995.0, close=3002.0)
    book.on_open({SYMBOL: entry}, session_open={PRODUCT: False}, dt=entry.datetime)
    pos = book.position_of(PRODUCT)
    assert pos is not None
    assert pos.entry_price == pytest.approx(3001.0)  # 开盘 + 1 跳滑点
    assert pos.stop == pytest.approx(2981.0)  # 成交定止损
    # 入场根即检查止损：low 跌破 → 按 min(stop, open) − 2 跳成交
    hit = bar(day, "10:00", open_=3000.0, high=3005.0, low=2970.0, close=2980.0)
    book.on_bar(PRODUCT, hit, dt=hit.datetime)
    assert book.position_of(PRODUCT) is None
    assert len(book.trades) == 1
    trade = book.trades[0]
    assert trade["exit_reason"] == SHADOW_STOP
    assert trade["exit_price"] == pytest.approx(2979.0)
    assert trade["r_multiple"] < 0
    assert guard.shadow_r_since_halt == pytest.approx(trade["r_multiple"])


def test_shadow_r_money_uses_design_1r_formula() -> None:
    """影子账本的 1R 金额与真实持仓同一 §4.6 口径（D-73）：含止损滑点与往返手续费。

    设计 §4.6「1R 金额」= (R + slip_stop_ticks × price_tick) × multiplier + roundtrip_fee；
    真实持仓由 `StopManager.on_fill` 写入该值。影子仓位若只用 `stop_dist × multiplier`，
    同一价格路径的 R 倍数会与真实成交不同，进而扭曲 HALT_NEW / 策略暂停的恢复判据。
    """
    book, guard = ledger()
    halt_guard(guard)
    days = trading_days()
    assert book.submit(
        strategy="SC",
        product=PRODUCT,
        symbol=SYMBOL,
        direction=1,
        ref_price=3001.0,
        stop_dist=20.0,
        atr=10.0,
        bar_datetime=ns(f"{days[0].isoformat()} 09:00"),
    )
    entry = bar(days[0], "10:00", open_=3000.0, high=3005.0, low=2995.0, close=3002.0)
    book.on_open({SYMBOL: entry}, session_open={PRODUCT: False}, dt=entry.datetime)
    state = book.stops.positions[PRODUCT]
    fee = book.cost.roundtrip_fee(PRODUCT, state.entry_price, 10.0, symbol=SYMBOL)
    slip = float(CFG.costs.default.slip_stop_ticks)
    expected = (20.0 + slip * 1.0) * 10.0 + float(fee)
    assert state.r_money == pytest.approx(expected)
    hit = bar(days[0], "10:00", open_=3000.0, high=3005.0, low=2970.0, close=2980.0)
    book.on_bar(PRODUCT, hit, dt=hit.datetime)
    trade = book.trades[0]
    assert trade["pnl"] / trade["r_multiple"] == pytest.approx(expected)


def test_halt_recovery_waits_for_cooldown_and_positive_shadow_r() -> None:
    """HALT_NEW → CAUTION 的恢复时点 = 冷却满且影子累计 > 0R（设计 §4.7）。"""
    book, guard = ledger()
    halt_guard(guard)
    days = trading_days()
    assert book.submit(
        strategy="SC",
        product=PRODUCT,
        symbol=SYMBOL,
        direction=1,
        ref_price=3001.0,
        stop_dist=20.0,
        atr=10.0,
        bar_datetime=ns(f"{days[0].isoformat()} 09:00"),
    )
    entry = bar(days[0], "10:00", open_=3000.0, high=3005.0, low=2995.0, close=3002.0)
    book.on_open({SYMBOL: entry}, session_open={PRODUCT: False}, dt=entry.datetime)
    assert book.request_exit("SC", PRODUCT, 1)
    exit_bar = bar(days[1], "09:00", open_=3040.0, high=3045.0, low=3035.0, close=3042.0)
    book.on_open_exits({SYMBOL: exit_bar}, dt=exit_bar.datetime)
    assert book.trades and book.trades[0]["r_multiple"] > 0
    assert book.trades[0]["exit_reason"] == SHADOW_EXIT
    cooldown = int(CFG.settings.guard.halt_cooldown_days)
    # 冷却未满：即使影子累计 > 0，仍停留在 HALT_NEW
    for index in range(cooldown - 1):
        guard.on_new_day(25500.0, trading_day=day_int(days[index]))
        guard.on_equity(25500.0)
        assert guard.state == HALT_NEW
    # 冷却满后的第一次盯市恢复为 CAUTION
    guard.on_new_day(25500.0, trading_day=day_int(days[cooldown - 1]))
    guard.on_equity(25500.0)
    assert guard.state == CAUTION
    assert guard.shadow_r_since_halt == 0.0


def test_shadow_stop_trails_to_breakeven_and_never_retreats() -> None:
    """影子仓位的止损按 §4.6 管理（设计 §4.7、DC-14）：1.5R 后保本、吊灯只向有利方向移动。

    只按初始止损平仓时，有利方向走到 1.5R 以上的影子交易会在回撤后仍以 -1R 离场，
    使「影子累计 > 0R / ≥ +2R」的恢复条件不可达（Q5、P2/P4）。
    """
    book, guard = ledger()
    halt_guard(guard)
    days = trading_days()
    assert book.submit(
        strategy="SC",
        product=PRODUCT,
        symbol=SYMBOL,
        direction=1,
        ref_price=3001.0,
        stop_dist=20.0,
        atr=10.0,
        bar_datetime=ns(f"{days[0].isoformat()} 09:00"),
    )
    entry = bar(days[0], "10:00", open_=3000.0, high=3005.0, low=2995.0, close=3002.0)
    book.on_open({SYMBOL: entry}, session_open={PRODUCT: False}, dt=entry.datetime)
    pos = book.position_of(PRODUCT)
    assert pos is not None
    assert pos.stop == pytest.approx(2981.0)  # 3000 开盘 + 1 跳滑点，止损距离 20
    # 有利方向到 +2R（MFE 3040）→ 保本/吊灯把止损上移，且入场根不触发
    up = bar(days[0], "11:00", open_=3002.0, high=3040.0, low=3000.0, close=3038.0)
    book.on_bar(PRODUCT, up, dt=up.datetime, atr_now=10.0)
    assert book.position_of(PRODUCT) is not None
    assert pos.stop > 2981.0
    raised = pos.stop
    # 回撤但未触止损 → 止损不回退
    down = bar(days[1], "09:00", open_=3030.0, high=3032.0, low=3020.0, close=3025.0)
    book.on_bar(PRODUCT, down, dt=down.datetime, atr_now=10.0)
    assert book.position_of(PRODUCT) is not None
    assert pos.stop >= raised
    # 跌回保本价 → 以保本附近（正 R）离场，而不是 -1R
    back = bar(days[1], "10:00", open_=3005.0, high=3006.0, low=2999.0, close=3000.0)
    book.on_bar(PRODUCT, back, dt=back.datetime, atr_now=10.0)
    assert book.position_of(PRODUCT) is None
    assert len(book.trades) == 1
    assert book.trades[0]["exit_reason"] == SHADOW_STOP
    assert book.trades[0]["r_multiple"] > -0.5
    assert guard.shadow_r_since_halt == pytest.approx(book.trades[0]["r_multiple"])


def test_shadow_time_stop_closes_at_next_open() -> None:
    """影子仓位沿用真实持仓的时间止损 T（设计 §4.6、§4.7 DC-14）。"""
    book, guard = ledger()
    halt_guard(guard)
    days = trading_days()
    assert book.submit(
        strategy="SC",
        product=PRODUCT,
        symbol=SYMBOL,
        direction=1,
        ref_price=3001.0,
        stop_dist=20.0,
        atr=10.0,
        bar_datetime=ns(f"{days[0].isoformat()} 09:00"),
    )
    entry = bar(days[0], "10:00", open_=3000.0, high=3005.0, low=2995.0, close=3002.0)
    book.on_open({SYMBOL: entry}, session_open={PRODUCT: False}, dt=entry.datetime)
    for clock in ("11:00", "13:30"):
        flat = bar(days[0], clock, open_=3002.0, high=3004.0, low=2998.0, close=3001.0)
        book.on_bar(PRODUCT, flat, dt=flat.datetime, atr_now=10.0, t_bars=2)
    assert PRODUCT in book.pending_exits
    nxt = bar(days[1], "09:00", open_=3001.0, high=3003.0, low=2999.0, close=3002.0)
    book.on_open_exits({SYMBOL: nxt}, dt=nxt.datetime)
    assert book.position_of(PRODUCT) is None
    assert book.trades and book.trades[0]["exit_reason"] == SHADOW_EXIT


def test_halt_without_shadow_profit_stays_halted() -> None:
    """影子账本无正 R 时 HALT_NEW 不得自动恢复（设计 §4.7）。"""
    _book, guard = ledger()
    halt_guard(guard)
    days = trading_days()
    for index in range(int(CFG.settings.guard.halt_cooldown_days) + 3):
        guard.on_new_day(25500.0, trading_day=day_int(days[index % len(days)]))
        guard.on_equity(25500.0)
    assert guard.state == HALT_NEW

def _bars_frame(days: list[date]) -> pd.DataFrame:
    rows = []
    price = 3000.0
    for day in days:
        for clock in SLOTS:
            rows.append(
                {
                    "datetime": ns(f"{day.isoformat()} {clock}"),
                    "trading_day": day_int(day),
                    "open": price,
                    "high": price + 8.0,
                    "low": price - 4.0,
                    "close": price + 6.0,
                    "volume": 25000,
                    "open_oi": 200000,
                    "close_oi": 200000,
                }
            )
            price += 6.0
    return pd.DataFrame(rows)


def _calendar_frame() -> pd.DataFrame:
    rows = []
    current = date(2025, 12, 25)
    while current <= date(2026, 12, 31):
        rows.append({"date": current.isoformat(), "trading": current.weekday() < 5})
        current += timedelta(days=1)
    return pd.DataFrame(rows)


def _make_store(tmp_path: Path, frame: pd.DataFrame, days: list[date]) -> KlineStore:
    store = KlineStore(tmp_path)
    store.save_calendar(_calendar_frame())
    meta = {"price_tick": 1.0, "volume_multiple": 10.0, "commission": 1.5,
            "margin": 3000.0, "pre_settlement": 3000.0, "expire_datetime": "2027-01-15"}
    store.save_contracts({SYMBOL: dict(meta)})
    store.save_atomic(SYMBOL, "1h", frame)
    store.save_rolls(
        PRODUCT,
        pd.DataFrame([{"trading_day": day_int(day), "contract": SYMBOL} for day in days]),
    )
    return store


class _ScriptedStrategy(Strategy):
    """按 (交易日, 槽位) 脚本发出 ENTRY 的测试策略（只验证引擎与影子账本联动）。"""

    name = "SC"
    PRODUCTS = (PRODUCT,)

    def __init__(self, cfg, scale="normal", script=None) -> None:
        super().__init__(cfg, scale)
        self.script = dict(script or {})

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": 5, "1d": 5}

    def on_bar(self, ctx: StrategyContext, bar_: Bar) -> list[Signal]:
        key = (int(bar_.trading_day), from_ns(int(bar_.datetime)).strftime("%H:%M"))
        if self.script.get(key) != "ENTRY" or ctx.position(self.name, bar_.product) is not None:
            return []
        atr = ctx.atr(bar_.product, "1h")
        if atr != atr or atr <= 0:
            return []
        return [
            entry_signal(
                strategy=self.name,
                scale=self.scale,
                product=bar_.product,
                period="1h",
                direction=1,
                bar_datetime=bar_.datetime,
                ref_price=float(bar_.close),
                atr=float(atr),
                stop_price=float(bar_.close) - 20.0,
                score=1.0,
                reason="SC_ENTRY",
            )
        ]


def test_engine_writes_shadow_ledger_for_rejected_entry(tmp_path: Path) -> None:
    """资金不足被风控拒绝的 ENTRY 在引擎中写入影子账本（设计 §4.7、§7.1）。"""
    days = trading_days(count=10)
    days_int = [day_int(day) for day in days]
    store = _make_store(tmp_path, _bars_frame(days), days)
    strategy = _ScriptedStrategy(CFG, script={(days_int[5], "09:00"): "ENTRY"})
    engine = BacktestEngine(
        CFG,
        store,
        [strategy],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        no_universe=True,
        capital=1200.0,  # 单手保证金安全线远低于该品种 → 风控拒绝
    )
    result = engine.run()
    assert result.trades == []  # 真实世界无成交
    shadow = result.stats.get("shadow_trades") or []
    assert shadow, "被拒 ENTRY 必须写入影子账本"
    assert shadow[0]["product"] == PRODUCT
    assert int(shadow[0]["entry_trading_day"]) >= days_int[5]

