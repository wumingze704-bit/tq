"""回测引擎：时序、成交与账务手算、风控拒绝、定投净值、换月、缺口与确定性（设计 §7.1）。"""

from __future__ import annotations

import math
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from backtest.costs import CostModel
from backtest.engine import BacktestEngine, run_backtest
from backtest.metrics import build_metrics
from cta.clock import from_ns
from cta.guard import CAUTION, NORMAL
from cta.config import load_research
from cta.data.store import KlineStore
from cta.models import Bar, Signal
from cta.strategies.base import Strategy, StrategyContext, entry_signal, exit_signal
from tests.fixtures.synth import ns

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")
PRODUCT = "c"
OLD = "DCE.c2701"
NEW = "DCE.c2705"
SLOTS = ("09:00", "10:00", "11:00", "13:30", "14:00")


def day_int(value: date) -> int:
    return value.year * 10000 + value.month * 100 + value.day


def trading_days(start: str = "2026-01-05", count: int = 8) -> list[date]:
    out: list[date] = []
    current = date.fromisoformat(start)
    while len(out) < count:
        if current.weekday() < 5:
            out.append(current)
        current += timedelta(days=1)
    return out


def calendar_frame() -> pd.DataFrame:
    """覆盖一整年的工作日日历（带前后余量，便于取前一交易日）。"""
    rows = []
    current = date(2025, 12, 25)
    while current <= date(2026, 12, 31):
        rows.append({"date": current.isoformat(), "trading": current.weekday() < 5})
        current += timedelta(days=1)
    return pd.DataFrame(rows)


def bars_frame(
    days: list[date],
    contract: str,
    *,
    start_price: float = 3000.0,
    step: float = 6.0,
    volume: int = 25000,
    close_oi: int = 200000,
    skip: set[tuple[int, str]] | None = None,
) -> pd.DataFrame:
    """连续上涨的合成 1H（open/close 连续，high +8、low −4），槽位固定 5 根/日。"""
    skip = skip or set()
    rows = []
    price = float(start_price)
    for day in days:
        day_key = day_int(day)
        for clock in SLOTS:
            if (day_key, clock) in skip:
                continue
            open_, close = price, price + step
            rows.append(
                {
                    "datetime": ns(f"{day.isoformat()} {clock}"),
                    "trading_day": day_key,
                    "open": open_,
                    "high": price + 8.0,
                    "low": price - 4.0,
                    "close": close,
                    "volume": int(volume),
                    "open_oi": int(close_oi),
                    "close_oi": int(close_oi),
                }
            )
            price = close
    return pd.DataFrame(rows)


def contracts_meta() -> dict:
    common = {"price_tick": 1.0, "volume_multiple": 10.0, "commission": 1.5, "margin": 3000.0,
              "pre_settlement": 3000.0, "expire_datetime": "2027-01-15"}
    return {OLD: dict(common), NEW: dict(common, expire_datetime="2027-05-15")}


def rolls_frame(days: list[date], switch_index: int | None = None) -> pd.DataFrame:
    rows = []
    for index, day in enumerate(days):
        contract = OLD if switch_index is None or index < switch_index else NEW
        rows.append({"trading_day": day_int(day), "contract": contract})
    return pd.DataFrame(rows)


def make_store(
    tmp_path: Path,
    frames: dict[str, pd.DataFrame],
    rolls: pd.DataFrame,
    contracts: dict | None = None,
) -> KlineStore:
    store = KlineStore(tmp_path)
    store.save_calendar(calendar_frame())
    store.save_contracts(contracts or contracts_meta())
    for symbol, frame in frames.items():
        store.save_atomic(symbol, "1h", frame)
    store.save_rolls(PRODUCT, rolls)
    return store


class ScriptedStrategy(Strategy):
    """按 (交易日, 槽位) 脚本发出 ENTRY / EXIT 的测试策略，只用于验证引擎时序与账务。"""

    name = "SC"
    PRODUCTS = (PRODUCT,)

    def __init__(self, cfg, scale="normal", script=None, stop_distance=20.0):
        super().__init__(cfg, scale)
        self.script = dict(script or {})
        self.stop_distance = float(stop_distance)
        self.seen: list[int] = []

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": 5, "1d": 5}

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        self.seen.append(int(bar.trading_day))
        key = (int(bar.trading_day), from_ns(int(bar.datetime)).strftime("%H:%M"))
        action = self.script.get(key)
        if action is None:
            return []
        atr = ctx.atr(bar.product, "1h")
        if not math.isfinite(atr) or atr <= 0:
            return []
        position = ctx.position(self.name, bar.product)
        if action == "ENTRY":
            if position is not None:
                return []
            return [
                entry_signal(
                    strategy=self.name,
                    scale=self.scale,
                    product=bar.product,
                    period="1h",
                    direction=1,
                    bar_datetime=bar.datetime,
                    ref_price=float(bar.close),
                    atr=atr,
                    stop_price=float(bar.close) - self.stop_distance,
                    score=1.0,
                    reason="SC_ENTRY",
                )
            ]
        if action == "EXIT" and position is not None:
            return [
                exit_signal(
                    strategy=self.name,
                    scale=self.scale,
                    product=bar.product,
                    period="1h",
                    direction=int(position.direction),
                    bar_datetime=bar.datetime,
                    ref_price=float(bar.close),
                    atr=atr,
                    reason="SC_EXIT",
                )
            ]
        return []


def test_single_uptrend_hand_calc(tmp_path: Path) -> None:
    """合成单边上涨序列上，成交时点与盈亏与手算一致（设计 §7.1「时序」「成交」）。"""
    days = trading_days(count=12)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    # 第 6 个交易日（索引 5）已有 25 根以上的 1H，ATR(20) 可用
    script = {(days_int[5], "09:00"): "ENTRY", (days_int[5], "13:30"): "EXIT"}
    strategy = ScriptedStrategy(CFG, script=script)
    result = run_backtest(
        CFG,
        store,
        [strategy],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        no_universe=True,
    )
    assert len(result.trades) == 1
    trade = result.trades[0]
    # 09:00 收盘 = 3000 + 6×26 = 3156；10:00 开盘同价 3156，开仓滑点 1 跳 → 3157
    assert trade["entry_price"] == pytest.approx(3157.0)
    # 设计 §4.6 平今规避：13:30 的策略退出延后到下一交易日 09:00 结算，10:00 开盘成交。
    # 次日 10:00 开盘 = 3000 + 6×31 = 3186，平仓滑点 1 跳 → 3185
    assert trade["exit_price"] == pytest.approx(3185.0)
    assert trade["entry_trading_day"] == days_int[5]
    assert trade["exit_trading_day"] == days_int[6]
    assert trade["exit_reason"] == "STRATEGY"
    model = CostModel(CFG.costs, "base", store.load_contracts())
    fees = (
        model.commission(PRODUCT, 3157.0, 10.0, "OPEN", symbol=OLD).commission
        # 平仓发生在下一交易日，按平昨费率（设计 §7.2 平今判定按交易日）
        + model.commission(PRODUCT, 3185.0, 10.0, "CLOSE", symbol=OLD).commission
    )
    assert trade["pnl"] == pytest.approx((3185.0 - 3157.0) * 10.0 - fees)
    assert trade["r_multiple"] == pytest.approx(trade["pnl"] / trade["r_money"])




def test_entry_bar_stop_checked_in_engine(tmp_path: Path) -> None:
    """设计 §7.1：入场根即检查止损，开盘后跌破止损按止损价成交（跳空时按开盘价）。"""
    days = trading_days(count=12)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    entry_day = days_int[5]
    mask = (frame["trading_day"] == entry_day) & (
        frame["datetime"] == ns(f"{days[5].isoformat()} 10:00")
    )
    frame.loc[mask, "low"] = frame.loc[mask, "open"] - 60.0
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    strategy = ScriptedStrategy(CFG, script={(days_int[5], "09:00"): "ENTRY"})
    result = run_backtest(
        CFG, store, [strategy], cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1], no_universe=True,
    )
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade["exit_reason"] == "STOP"
    stop = trade["entry_price"] - 20.0
    slip = CFG.costs.default.slip_stop_ticks * 1.0
    assert trade["exit_price"] == pytest.approx(min(stop, trade["entry_price"]) - slip)


def test_risk_reject_matches_live_rules(tmp_path: Path) -> None:
    """资金不足时风控拒绝与实盘一致：不产生成交，信号写入影子账本（设计 §4.5）。"""
    days = trading_days(count=12)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    strategy = ScriptedStrategy(CFG, script={(days_int[5], "09:00"): "ENTRY"})
    engine = BacktestEngine(
        CFG, store, [strategy], cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1], no_universe=True, capital=3000.0,
    )
    result = engine.run()
    assert result.trades == []
    reasons = [record.reason for record in engine.portfolio.shadow]
    assert any(reason.startswith("REJECT_RISK") for reason in reasons)


def test_deposit_keeps_nav_continuous(tmp_path: Path) -> None:
    """每月第一个交易日开盘前入金 1,000 元，按净值单位记账，净值不跳变（设计 §4.4、§7.1）。"""
    days = trading_days(start="2026-01-26", count=12)  # 跨 1 月 → 2 月
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    result = run_backtest(
        CFG, store, [], cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1], no_universe=True, products=[PRODUCT],
    )
    units = [row["units"] for row in result.equity_daily]
    equities = [row["equity"] for row in result.equity_daily]
    navs = [row["nav"] for row in result.equity_daily]
    assert max(units) == pytest.approx(31000.0)
    jumps = [equities[i] - equities[i - 1] for i in range(1, len(equities))]
    assert any(jump == pytest.approx(1000.0) for jump in jumps)
    assert all(nav == pytest.approx(1.0) for nav in navs)



def test_roll_isomorphic_with_roll_plan(tmp_path: Path) -> None:
    """换月两腿：日盘第二根开盘换月、两腿各计手续费、新腿成交后价格平移（设计 §6.2、§7.1）。"""
    days = trading_days(count=12)
    days_int = [day_int(day) for day in days]
    old_frame = bars_frame(days, OLD)
    new_frame = bars_frame(days, NEW, start_price=3030.0)  # 两合约长期并存，新合约整体高 30 点
    old_frame["close_oi"] = 100000
    new_frame["close_oi"] = 300000
    store = make_store(
        tmp_path, {OLD: old_frame, NEW: new_frame}, rolls_frame(days, switch_index=8)
    )
    script = {(days_int[5], "09:00"): "ENTRY", (days_int[11], "13:30"): "EXIT"}
    strategy = ScriptedStrategy(CFG, script=script)
    result = run_backtest(
        CFG, store, [strategy], cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1], no_universe=True,
    )
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade["symbol"] == NEW  # 换月后持仓合约已切换
    old_leg = float(old_frame[old_frame["trading_day"] == days_int[9]]["open"].iloc[1]) - 1.0
    new_leg = float(new_frame[new_frame["trading_day"] == days_int[9]]["open"].iloc[1]) + 1.0
    assert trade["entry_price"] == pytest.approx(3157.0 + (new_leg - old_leg))  # 价格按两腿成交价平移
    model = CostModel(CFG.costs, "base", store.load_contracts())
    expected_fee = (
        model.commission(PRODUCT, 3157.0, 10.0, "OPEN", symbol=OLD).commission
        + model.commission(PRODUCT, old_leg, 10.0, "CLOSE", symbol=OLD).commission
        + model.commission(PRODUCT, new_leg, 10.0, "OPEN", symbol=NEW).commission
        + model.commission(PRODUCT, trade["exit_price"], 10.0, "CLOSE", symbol=NEW).commission
    )
    assert trade["commission"] == pytest.approx(expected_fee)  # 换月两腿各计手续费


def test_shared_roll_map_across_runs_reads_contract_once(tmp_path: Path) -> None:
    """D-59 回归：一次 wf 内跨 run 共享 RollMap，具体合约 CSV 只读一次（设计 §7.4 第 2 条）。"""
    from cta.data.roll import RollMap

    days = trading_days(count=20)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    reads: dict[tuple[str, str], int] = {}
    original = store.load

    def counting(symbol, period, end=None):
        key = (str(symbol), str(period))
        reads[key] = reads.get(key, 0) + 1
        return original(symbol, period, end=end)

    store.load = counting  # type: ignore[method-assign]
    roll = RollMap(store)
    cost = CostModel(CFG.costs, "base", store.load_contracts())
    first = run_backtest(
        CFG, store, [], cost=cost, data_end=days_int[-1], products=[PRODUCT], roll=roll
    )
    second = run_backtest(
        CFG, store, [], cost=cost, data_end=days_int[-1], products=[PRODUCT], roll=roll
    )
    # 第二个 run 完全复用缓存：同一 (合约, 周期) 只读一次 CSV
    assert reads.get((OLD, "1h")) == 1
    assert reads.get((OLD, "1d")) == 1
    assert second.equity_daily == first.equity_daily
    assert second.stats == first.stats


def test_market_reads_do_not_cross_data_end(tmp_path: Path) -> None:
    """D-60 回归：回测的原始 K 线读取不越过 data_end（设计 §3.5 第 8 条、§7.3 S6、规则页 Q2）。"""
    days = trading_days(count=20)
    days_int = [day_int(day) for day in days]
    data_end = days_int[5]
    beyond = trading_days(start="2026-03-02", count=4)
    frame = bars_frame(days + beyond, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    observed = {"max": 0}
    original = store.load

    def counting(symbol, period, end=None):
        result = original(symbol, period, end=end)
        if not result.empty:
            observed["max"] = max(observed["max"], int(result["trading_day"].max()))
        return result

    store.load = counting  # type: ignore[method-assign]
    cost = CostModel(CFG.costs, "base", store.load_contracts())
    run_backtest(CFG, store, [], cost=cost, data_end=data_end, products=[PRODUCT], no_universe=True)
    assert observed["max"] <= data_end


def test_pool_point_in_time(tmp_path: Path) -> None:
    """交易池只用当时可得数据重算，未来数据不改变历史判定（设计 §4.2、§7.1）。"""
    days = trading_days(count=20)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    full = BacktestEngine(
        CFG, store, [], cost=CostModel(CFG.costs, "base", store.load_contracts()), data_end=days_int[-1], products=[PRODUCT]
    )
    full.run()
    cut = BacktestEngine(
        CFG, store, [], cost=CostModel(CFG.costs, "base", store.load_contracts()), data_end=days_int[11], products=[PRODUCT]
    )
    cut.run()
    assert cut.universe_history
    for day, status in cut.universe_history.items():
        assert full.universe_history[day] == status


def test_gap_day_has_no_signals(tmp_path: Path) -> None:
    """缺口所在交易日不产生信号（设计 §7.1「数据」）。"""
    days = trading_days(count=12)
    days_int = [day_int(day) for day in days]
    gap_day = days_int[6]
    skip = {(gap_day, clock) for clock in SLOTS[1:]}
    frame = bars_frame(days, OLD, skip=skip)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    script = {(gap_day, "09:00"): "ENTRY", (days_int[7], "09:00"): "ENTRY"}
    strategy = ScriptedStrategy(CFG, script=script)
    run_backtest(
        CFG, store, [strategy], cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1], no_universe=True,
    )
    assert gap_day not in strategy.seen
    assert days_int[7] in strategy.seen


def test_data_start_keeps_warmup_history(tmp_path: Path) -> None:
    """trade_start 之前历史保留给指标/Regime/策略状态，事件、净值与成交只能从 trade_start 开始（设计 §7.1）。"""
    days = trading_days(count=20)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    strategy = ScriptedStrategy(CFG, script={(days_int[5], "09:00"): "ENTRY"})
    start = days_int[10]
    engine = BacktestEngine(
        CFG,
        store,
        [strategy],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        trade_start=start,
        no_universe=True,
    )
    result = engine.run()

    assert int(engine._frames[PRODUCT]["trading_day"].min()) < start
    # 预热期策略状态机照常运行（与 trade_start 无关），信号在仲裁前丢弃。
    assert strategy.seen and min(strategy.seen) < start
    assert int(engine.stats["pre_trade"]) > 0
    assert all(int(row["trading_day"]) >= start for row in result.equity_daily)
    mask = engine._frames[PRODUCT]["trading_day"] == start
    index = engine._index_of[PRODUCT][int(engine._frames[PRODUCT].loc[mask, "datetime"].iloc[0])]
    # 折起点的指标已由预热历史计算，不是 NaN。
    assert math.isfinite(float(engine._frames[PRODUCT]["atr"].iloc[index]))


def test_determinism_two_runs_identical(tmp_path: Path) -> None:
    """同一配置连续运行两次，metrics.json 完全一致（设计 §7.4 第 8 条）。"""
    days = trading_days(count=12)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    script = {(days_int[5], "09:00"): "ENTRY", (days_int[7], "13:30"): "EXIT"}
    outputs = []
    for _ in range(2):
        strategy = ScriptedStrategy(CFG, script=script)
        result = run_backtest(
            CFG, store, [strategy], cost=CostModel(CFG.costs, "base", store.load_contracts()),
            data_end=days_int[-1], no_universe=True,
        )
        outputs.append(build_metrics(result.trades, result.equity_daily, cfg=CFG, stats=result.stats))
    assert outputs[0] == outputs[1]



def test_reentry_after_close(tmp_path: Path) -> None:
    """平仓后策略上下文不再看到旧持仓，可以再次开仓（D-10 回归）。"""
    days = trading_days(count=14)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    script = {
        (days_int[5], "09:00"): "ENTRY",
        (days_int[6], "13:30"): "EXIT",
        (days_int[8], "09:00"): "ENTRY",
        (days_int[9], "13:30"): "EXIT",
    }
    strategy = ScriptedStrategy(CFG, script=script)
    result = run_backtest(
        CFG, store, [strategy], cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1], no_universe=True,
    )
    assert len(result.trades) == 2
    assert result.trades[0]["entry_trading_day"] < result.trades[1]["entry_trading_day"]



# -- 第二代 c8：换月换算、盯市时点、可疑跳变（设计 §7.1、§6.1、01-data §3.7） -------


def trend_frame(
    days: list[date],
    contract: str,
    *,
    start_price: float = 3000.0,
    rise: float = 6.0,
    fall: float = 8.0,
    rise_days: int = 4,
    fall_days: int = 6,
    spread: float = 10.0,
) -> pd.DataFrame:
    """先涨后跌再走平的合成 1H（盯市与回撤状态迁移的行为检查）。"""
    rows = []
    price = float(start_price)
    for index, day in enumerate(days):
        for clock in SLOTS:
            if index < rise_days:
                close = price + rise
            elif index < rise_days + fall_days:
                close = price - fall
            else:
                close = price
            rows.append(
                {
                    "datetime": ns(f"{day.isoformat()} {clock}"),
                    "trading_day": day_int(day),
                    "open": price,
                    "high": max(price, close) + spread,
                    "low": min(price, close) - spread,
                    "close": close,
                    "volume": 25000,
                    "open_oi": 200000,
                    "close_oi": 200000,
                }
            )
            price = close
    return pd.DataFrame(rows)


class StateRecorder(BacktestEngine):
    """记录每次仲裁前的权益与风控状态（验证盯市先于仲裁，设计 §7.1「时序」）。"""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.observed: list[tuple[int, float, str]] = []

    def _arbitrate(self, signals, rows) -> None:  # type: ignore[override]
        self.observed.append((int(self.current_dt), float(self.equity), str(self.guard.state)))
        super()._arbitrate(signals, rows)


def test_roll_boundary_entry_ref_converted_by_gap(tmp_path: Path) -> None:
    """设计 §6.1、§7.1 P6：信号在旧合约、执行已换到新主力 → ref_price 按 gap 换算后成交。"""
    days = trading_days(count=14)
    days_int = [day_int(day) for day in days]
    old_frame = bars_frame(days, OLD)
    new_frame = bars_frame(days, NEW, start_price=3060.0)  # 两合约并存，新合约整体高 60 点
    old_frame["close_oi"] = 100000
    new_frame["close_oi"] = 300000
    store = make_store(
        tmp_path, {OLD: old_frame, NEW: new_frame}, rolls_frame(days, switch_index=8)
    )
    script = {(days_int[7], "14:00"): "ENTRY", (days_int[10], "09:00"): "EXIT"}
    strategy = ScriptedStrategy(CFG, script=script, stop_distance=15.0)
    engine = BacktestEngine(
        CFG, store, [strategy], cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1], no_universe=True,
    )
    result = engine.run()
    assert result.stats["roll_ref_shift"] >= 1
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade["symbol"] == NEW  # 新开仓一律使用当时的 underlying_symbol
    bar = new_frame[
        (new_frame["trading_day"] == days_int[8])
        & (new_frame["datetime"] == ns(f"{days[8].isoformat()} 09:00"))
    ]
    expected = float(bar["open"].iloc[0]) + 2.0  # 09:00 时段首根：1 跳 + 额外 1 跳
    assert trade["entry_price"] == pytest.approx(expected)


def test_mark_to_market_state_updated_before_arbitration(tmp_path: Path) -> None:
    """设计 §7.1「时序」、§4.7：每根 1H 先按收盘价盯市并迁移状态，再仲裁。

    单笔 1 手最多承担 2% × E_ref 的风险，且 §4.6 冷却期（D-55）阻止当日连续再入场，
    因此用一个跳空缺口实现 ≥7% 的回撤：跳空当日先成交止损、再盯市，状态必须在同一根仲裁前迁移。
    """
    days = trading_days(count=20)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    gap_day = days_int[6]
    mask = frame["trading_day"] >= gap_day
    for column in ("open", "high", "low", "close"):
        frame.loc[mask, column] = frame.loc[mask, column].astype(float) - 260.0
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    script = {(days_int[5], "09:00"): "ENTRY"}
    strategy = ScriptedStrategy(CFG, script=script, stop_distance=50.0)
    engine = StateRecorder(
        CFG, store, [strategy], cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1], no_universe=True,
    )
    engine.run()
    assert engine.guard.state == CAUTION
    peak = max(equity for _, equity, _ in engine.observed)
    threshold = peak * (1.0 - float(CFG.settings.guard.caution_dd))
    first = next(i for i, (_, _, state) in enumerate(engine.observed) if state != NORMAL)
    assert engine.observed[first][2] == CAUTION
    assert engine.observed[first][1] <= threshold + 1e-6
    assert engine.observed[first - 1][1] > threshold


def test_suspicious_jump_blocks_entries_on_that_day(tmp_path: Path) -> None:
    """设计 01-data §3.7：可疑跳变当日禁止该品种开仓（数据质量与引擎口径）。"""
    from cta.data.quality import suspicious_jump_days

    days = trading_days(count=12)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    jump_day = days_int[6]
    mask = frame["trading_day"] == jump_day
    for column in ("open", "high", "low", "close"):
        frame.loc[mask, column] = frame.loc[mask, column] * 1.5
    estimated = suspicious_jump_days(
        frame.assign(contract=OLD),
        CFG.universe.products[PRODUCT].limit_pct,
        CFG.universe.rules.jump_quantile,
        CFG.universe.rules.jump_window_days,
    )
    assert jump_day in estimated
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    engine = BacktestEngine(
        CFG, store, [], cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1], products=[PRODUCT], no_universe=True,
    )
    assert jump_day in engine._jump[PRODUCT]
    engine.current_day = jump_day
    assert PRODUCT in engine._spike_products()
    engine.current_day = days_int[2]
    assert PRODUCT not in engine._spike_products()



def test_funnel_counts_triggered_entries(tmp_path: Path) -> None:
    """D-27 回归：漏斗的 TRIGGERED 按仲裁前 ENTRY 信号数累计（设计 §7.3 S2/S3）。"""
    days = trading_days(count=12)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    script = {(days_int[5], "09:00"): "ENTRY", (days_int[6], "09:00"): "ENTRY"}
    strategy = ScriptedStrategy(CFG, script=script)
    result = run_backtest(
        CFG, store, [strategy], cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1], no_universe=True,
    )
    funnel = result.stats.get("funnel") or []
    triggered = sum(int((item.get("counts") or {}).get("TRIGGERED", 0)) for item in funnel)
    entries = sum(int((item.get("counts") or {}).get("ENTRY", 0)) for item in funnel)
    assert triggered >= 1
    assert triggered == entries  # ENTRY 与 TRIGGERED 同口径


# -- D-32 回归：保证金数据缺失的品种不得中断运行（设计 §7.2「校验失败的信号被拒绝」） ----------
DEAD = "lr"
DEAD_CONTRACT = "CZCE.LR207"


def dead_contracts_meta() -> dict:
    """近乎无成交品种：有合约元数据与 K 线，但快照没有 `margin`，保证金率无法反算。"""
    meta = contracts_meta()
    meta[DEAD_CONTRACT] = {
        "price_tick": 1.0,
        "volume_multiple": 20.0,
        "commission": None,
        "margin": None,
        "pre_settlement": 2500.0,
        "expire_datetime": "2027-01-15",
    }
    return meta


class TwoProductStrategy(ScriptedStrategy):
    """同时作用于两个品种的测试策略（第二个品种的合约没有 `margin` 快照）。"""

    PRODUCTS = (PRODUCT, DEAD)


def make_two_product_store(tmp_path: Path, days: list[date]) -> KlineStore:
    store = KlineStore(tmp_path)
    store.save_calendar(calendar_frame())
    store.save_contracts(dead_contracts_meta())
    store.save_atomic(OLD, "1h", bars_frame(days, OLD))
    store.save_atomic(DEAD_CONTRACT, "1h", bars_frame(days, DEAD_CONTRACT, start_price=2500.0))
    store.save_rolls(PRODUCT, rolls_frame(days))
    store.save_rolls(DEAD, rolls_frame(days).assign(contract=DEAD_CONTRACT))
    return store


def test_arbitration_skips_products_without_signal(tmp_path: Path) -> None:
    """D-32 回归：只有产生信号的品种才计算费用与保证金（设计 §7.2、§5.13 批量仲裁）。"""
    days = trading_days(count=12)
    days_int = [day_int(day) for day in days]
    store = make_two_product_store(tmp_path, days)
    script = {(days_int[5], "09:00"): "ENTRY", (days_int[5], "13:30"): "EXIT"}
    strategy = ScriptedStrategy(CFG, script=script)
    result = run_backtest(
        CFG,
        store,
        [strategy],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        no_universe=True,
        products=[PRODUCT, DEAD],
    )
    assert [trade["product"] for trade in result.trades] == [PRODUCT]


def test_entry_signal_without_margin_is_rejected(tmp_path: Path) -> None:
    """D-32 回归：信号品种缺少保证金率时按校验失败拒绝并记入影子账本，不中断整次运行。"""
    days = trading_days(count=12)
    days_int = [day_int(day) for day in days]
    store = make_two_product_store(tmp_path, days)
    strategy = TwoProductStrategy(
        CFG,
        script={(days_int[5], "09:00"): "ENTRY", (days_int[5], "13:30"): "EXIT"},
    )
    engine = BacktestEngine(
        CFG,
        store,
        [strategy],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        no_universe=True,
        products=[PRODUCT, DEAD],
    )
    engine.run()
    assert [trade["product"] for trade in engine.trades] == [PRODUCT]
    reasons = [record.reason for record in engine.portfolio.shadow if record.product == DEAD]
    assert reasons
    assert all(reason.startswith("REJECT_RISK") for reason in reasons)


# -- D-33 回归：覆盖率只统计 ACTIVE 交易日（设计 §7.3 S1「已可交易品种」） ----------------------
def test_coverage_counts_only_active_days(tmp_path: Path) -> None:
    """从未入池的品种不参与 S1 覆盖率检查；ACTIVE 交易日的 20 日无效仍判缺陷。"""
    days = trading_days(count=60)
    days_int = [day_int(day) for day in days]
    store = make_store(tmp_path, {OLD: bars_frame(days, OLD)}, rolls_frame(days))
    engine = BacktestEngine(
        CFG,
        store,
        [],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        products=[PRODUCT],
    )
    frame = engine._frames[PRODUCT].copy()
    all_days = sorted({int(day) for day in frame["trading_day"]})
    bad_days = all_days[25:45]  # 指标自然有效之后人为置为无效的连续 20 个交易日
    frame.loc[frame["trading_day"].isin(bad_days), ["atr", "vol_ratio"]] = float("nan")
    engine._frames[PRODUCT] = frame
    engine._warmup_day[PRODUCT] = 0

    # 该品种在这 20 天从未 ACTIVE（例如始终被流动性规则剔除）→ 不计
    engine._active_days = {PRODUCT: set()}
    assert engine._coverage_stats()[PRODUCT]["max_invalid_run"] == 0

    # 这 20 天为 ACTIVE → 连续 20 个交易日指标无效，计入
    engine._active_days = {PRODUCT: set(bad_days)}
    assert engine._coverage_stats()[PRODUCT]["max_invalid_run"] == len(bad_days)

    # `--no-universe` 运行没有交易池：按全部交易日统计（否则 D-33 的修复会漏掉固定全池对照）
    engine.no_universe = True
    assert engine._coverage_stats()[PRODUCT]["max_invalid_run"] == len(bad_days)


# -- D-55/D-56/D-57/D-58 回归：引擎必须执行 §4.5/§4.6/§7.1 的状态同步 ---------------------------


def test_entry_abandon_releases_reservation(tmp_path: Path) -> None:
    """D-57 回归：开仓放弃（ENTRY_ABANDON）必须释放 pending，否则该品种永久锁定（设计 §4.5 第 3 条）。"""
    days = trading_days(count=12)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    gap_day = days[5]
    mask = (frame["trading_day"] == days_int[5]) & (
        frame["datetime"] == ns(f"{gap_day.isoformat()} 10:00")
    )
    # 下一根开盘向上跳空 14 点 ≫ abandon_dev_atr × ATR(1H) → 放弃开仓
    frame.loc[mask, ["open", "high", "low", "close"]] = [3170.0, 3178.0, 3164.0, 3176.0]
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    script = {(days_int[5], "09:00"): "ENTRY", (days_int[6], "09:00"): "ENTRY"}
    strategy = ScriptedStrategy(CFG, script=script)
    engine = BacktestEngine(
        CFG,
        store,
        [strategy],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        no_universe=True,
    )
    engine.run()
    assert engine.stats["entry_abandon"] == 1
    assert engine.state.pending == {}
    assert engine.state.pending_products == set()
    # 放弃后该品种未被永久锁定：次日信号仍能开仓
    position = engine.stops.positions.get(PRODUCT)
    assert position is not None and int(position.entry_trading_day) == days_int[6]


def test_breakeven_releases_heat(tmp_path: Path) -> None:
    """D-56 回归：持仓进入保本后不再计入组合 Heat（设计 §4.5 第 10 条）。"""
    days = trading_days(count=12)
    days_int = [day_int(day) for day in days]
    # 单边上涨序列：MFE 随持仓自然增长到 1.5R 以上，吊灯线始终低于后续 low，持仓保持到运行结束
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    strategy = ScriptedStrategy(CFG, script={(days_int[5], "09:00"): "ENTRY"})
    engine = BacktestEngine(
        CFG,
        store,
        [strategy],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        no_universe=True,
    )
    engine.run()
    position = engine.stops.positions.get(PRODUCT)
    assert position is not None and position.phase in ("BREAKEVEN", "TRAILING")
    assert engine.state.heat_money == pytest.approx(0.0)
    assert engine.state.held[PRODUCT].risk_money == pytest.approx(0.0)


def test_engine_enforces_strategy_cooldown(tmp_path: Path) -> None:
    """D-55 回归：任何原因平仓后同策略同品种 6 根 1H 内不得开仓（设计 §4.6「冷却期」）。"""
    days = trading_days(count=12)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    script = {
        (days_int[5], "09:00"): "ENTRY",
        (days_int[5], "13:30"): "EXIT",  # 当日平今规避 → 次日 09:00 结算、10:00 成交
        (days_int[6], "10:00"): "ENTRY",  # 平仓当根即再入场 → 必须被冷却期拒绝
    }
    strategy = ScriptedStrategy(CFG, script=script)
    engine = BacktestEngine(
        CFG,
        store,
        [strategy],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        no_universe=True,
    )
    engine.run()
    assert len(engine.trades) == 1
    closed = engine.stops.positions[PRODUCT]
    assert closed.phase == "CLOSED" and closed.exit_reason == "STRATEGY"
    assert any("cooldown" in record.reason for record in engine.portfolio.shadow)


class MarginRecorder(BacktestEngine):
    """记录换月新腿成交后的保证金占用（验证 D-58）。"""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.margin_after_roll: float | None = None

    def _step(self, dt: int) -> None:  # type: ignore[override]
        super()._step(dt)
        item = self.state.held.get(PRODUCT)
        if item is not None and str(item.symbol) == NEW and self.margin_after_roll is None:
            self.margin_after_roll = float(self.state.used_margin)


def test_roll_updates_margin_reservation(tmp_path: Path) -> None:
    """D-58 回归：换月新腿成交后保证金占用按新合约真实价格重算（设计 §7.1「资金与交易池」）。"""
    days = trading_days(count=12)
    days_int = [day_int(day) for day in days]
    old_frame = bars_frame(days, OLD)
    new_frame = bars_frame(days, NEW, start_price=3600.0)  # 新合约价格高 600 点 → 保证金更大
    old_frame["close_oi"] = 100000
    new_frame["close_oi"] = 300000
    store = make_store(
        tmp_path, {OLD: old_frame, NEW: new_frame}, rolls_frame(days, switch_index=8)
    )
    strategy = ScriptedStrategy(CFG, script={(days_int[5], "09:00"): "ENTRY"})
    engine = MarginRecorder(
        CFG,
        store,
        [strategy],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        no_universe=True,
    )
    engine.run()
    executed = [
        row
        for row in old_frame[old_frame["trading_day"] == days_int[9]]["datetime"].tolist()
    ]
    new_open = float(
        new_frame.loc[new_frame["datetime"] == executed[1], "open"].iloc[0]
    )
    new_leg = new_open + float(CFG.costs.default.slip_entry_ticks)
    rate = engine.cost.margin_rate(PRODUCT, symbol=NEW)
    expected = new_leg * 10.0 * float(rate)
    assert engine.margin_after_roll == pytest.approx(expected)
    assert engine.state.held[PRODUCT].margin == pytest.approx(expected)


def test_flatten_reaches_locked_and_sim_reset_allows_new_entries(tmp_path: Path) -> None:
    """FLATTEN 无持仓时进入 LOCKED，`bt_lock_days` 后模拟复位并恢复开仓（设计 §4.7、§7.10 P3/Q5）。

    D-75 回归：引擎曾只在 FLATTEN 时登记平仓，从不调用 `on_flat_done()`，
    导致 LOCKED 与模拟复位在回测中不可达，FLATTEN 后永久停止开仓。
    """
    days = trading_days(count=30)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    script = {(days_int[25], "09:00"): "ENTRY", (days_int[26], "09:00"): "EXIT"}
    strategy = ScriptedStrategy(CFG, script=script)
    engine = BacktestEngine(
        CFG,
        store,
        [strategy],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        no_universe=True,
    )
    # 风控峰值抬高到 1.25 → 首日盯市回撤 20% ≥ flatten_dd（18%），触发 FLATTEN（无持仓）
    engine.guard.guard_peak_nav = 1.25
    result = engine.run()
    assert engine.guard.flatten_events, "FLATTEN 无持仓时应进入 LOCKED 并在 bt_lock_days 后记录模拟复位"
    assert engine.guard.flatten_events[0]["reason"] == "SIM_RESET"
    assert len(result.trades) == 1


class ScaleProbe(Strategy):
    """记录每次 1H 结算时实际生效的尺度与参数（设计 §5.14）。"""

    name = "A"

    def __init__(self, cfg, scale="normal"):
        super().__init__(cfg, scale)
        self.scales: list[str] = []

    def warmup_bars(self) -> dict[str, int]:
        return {"1h": 5, "1d": 5}

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]:
        self.scales.append(str(self.scale))
        return []


def test_caution_forces_conservative_scale_in_backtest(tmp_path: Path) -> None:
    """设计 §5.14：CAUTION 期间所有策略强制保守尺度（参数实际切换，不只是报告）。

    D-76 回归：引擎曾只把逐折尺度写进策略参数，`CAUTION` 与连亏降档只体现在
    `scale_usage_time` 报告里，真实信号仍按逐折尺度计算（报告与实现不一致）。
    """
    days = trading_days(count=10)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    strategy = ScaleProbe(CFG, NORMAL)
    engine = BacktestEngine(
        CFG,
        store,
        [strategy],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        no_universe=True,
        products=[PRODUCT],
        scale_plan={days_int[0]: "aggressive"},
    )
    # 风控峰值 1.08 → 回撤 7.4%：NORMAL → CAUTION（7% ≤ dd < 12%）
    engine.guard.guard_peak_nav = 1.08
    engine.guard.on_equity(30000.0)
    assert engine.guard.state == CAUTION
    engine.run()
    assert engine.guard.state == CAUTION
    assert strategy.scales and set(strategy.scales) == {"conservative"}
    conservative = dict(CFG.strategies.strategies["A"].params["conservative"])
    assert dict(strategy.params) == conservative
    usage = engine.stats["scale_usage_time"]["A"]
    assert set(usage) == {"conservative"}
    assert sum(usage.values()) == len(engine.equity_daily)


def test_universe_hysteresis_keeps_product_for_two_days(tmp_path: Path) -> None:
    """设计 §4.2 规则 2：已在池品种按 1.15L 连续 `pool_exit_days` 日出池。

    D-77 回归：`BacktestEngine._update_universe` 调 `evaluate_snapshot` 时没有传
    `prev_status` / `prev_exit_days`，滞回在回测中完全失效（保证金一超过 L 就出池），
    使交易池与 E 的排名样本失去设计要求的连续性。
    """
    from dataclasses import replace

    from cta.universe import EXCLUDED

    days = trading_days(count=70)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD, volume=150000, close_oi=200000)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    engine = BacktestEngine(
        CFG,
        store,
        [ScaleProbe(CFG, NORMAL)],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        no_universe=False,
        products=[PRODUCT],
    )
    real = engine._margin_source.estimate

    def estimate(product, price, multiplier):
        base = real(product, price, multiplier)
        cap = float(CFG.settings.risk.per_lot_margin_pct) * engine.guard.equity_ref()
        day = int(engine.current_day)
        if day <= days_int[65]:
            value = 0.8 * cap  # 安全线内
        elif day <= days_int[66]:
            value = 1.04 * cap  # 滞回带 L < m ≤ 1.15L：仍保持 ACTIVE
        else:
            value = 1.20 * cap  # > 1.15L：连续 pool_exit_days(2) 日后出池
        return replace(base, margin_per_lot=value)

    engine._margin_source.estimate = estimate  # type: ignore[assignment]
    engine.run()
    history = engine.universe_history
    assert history[days_int[65]][PRODUCT] != EXCLUDED  # 安全线内
    assert history[days_int[66]][PRODUCT] != EXCLUDED  # 滞回带内仍留池
    assert history[days_int[67]][PRODUCT] != EXCLUDED  # 超 1.15L 的第 1 天仍留池
    assert history[days_int[68]][PRODUCT] == EXCLUDED  # 连续 2 日超 1.15L → 出池


def test_demoted_strategy_uses_conservative_scale_in_backtest(tmp_path: Path) -> None:
    """设计 §4.7 / §5.14：同一策略连续 4 笔亏损降为保守尺度后，回测里参数实际切到保守。"""
    days = trading_days(count=10)
    days_int = [day_int(day) for day in days]
    frame = bars_frame(days, OLD)
    store = make_store(tmp_path, {OLD: frame}, rolls_frame(days))
    strategy = ScaleProbe(CFG, NORMAL)
    engine = BacktestEngine(
        CFG,
        store,
        [strategy],
        cost=CostModel(CFG.costs, "base", store.load_contracts()),
        data_end=days_int[-1],
        no_universe=True,
        products=[PRODUCT],
        scale_plan={days_int[0]: "aggressive"},
    )
    for _ in range(int(CFG.settings.guard.strategy_loss_demote)):
        engine.guard.on_trade_result("A", -1.0)
    assert "A" in engine.guard.strategy_demoted
    engine.run()
    assert engine.guard.state != CAUTION  # 仅降档，账户状态仍为 NORMAL
    assert strategy.scales and set(strategy.scales) == {"conservative"}
    conservative = dict(CFG.strategies.strategies["A"].params["conservative"])
    assert dict(strategy.params) == conservative


