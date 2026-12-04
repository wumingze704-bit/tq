"""策略 E 单元测试：周排名、min_active、候选过滤、1H 择时、2K 退出、无未来函数。设计 §5.7。"""

from __future__ import annotations

import pandas as pd
import pytest

from cta.clock import to_ns
from cta.config import load_research
from cta.models import Bar, PositionState
from cta.strategies.e_xsmom import XSMomStrategy
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CFG = load_research(ROOT / "config")


def trading_days(count: int, start: str = "2025-07-01") -> list[int]:
    out: list[int] = []
    current = datetime.fromisoformat(start).date()
    while len(out) < count:
        if current.weekday() < 5:
            out.append(int(current.strftime("%Y%m%d")))
        current += timedelta(days=1)
    return out


def daily_frame(days: list[int], closes: list[float], contract: str = "DCE.c2701") -> pd.DataFrame:
    return pd.DataFrame(
        {
            "trading_day": days,
            "contract": [contract] * len(days),
            "open": closes,
            "high": [value + 1.0 for value in closes],
            "low": [value - 1.0 for value in closes],
            "close": closes,
            "volume": [1000.0] * len(days),
            "close_oi": [10000.0] * len(days),
        }
    )


class FakeContext:
    def __init__(
        self,
        daily: dict[str, pd.DataFrame],
        frame: pd.DataFrame,
        contracts: dict[str, pd.DataFrame] | None = None,
    ) -> None:
        self.daily = daily
        self.frame = frame
        self.contracts = dict(contracts or {})
        self.index = len(frame) - 1
        self.pos = None
        self.next_day = 0
        self.warmed_flag = True
        self.active = sorted(daily)

    def bars(self, product: str, period: str, n: int) -> pd.DataFrame:
        if period == "1d":
            return self.daily[product].tail(int(n))
        return self.frame.iloc[max(0, self.index + 1 - int(n)) : self.index + 1]

    def contract_series(self, contract: str, period: str, n: int) -> pd.DataFrame:
        del period
        if str(contract) in self.contracts:
            return self.contracts[str(contract)].tail(int(n))
        for frame in self.daily.values():
            subset = frame[frame["contract"].astype(str) == str(contract)]
            if not subset.empty:
                return subset.tail(int(n))
        return pd.DataFrame()

    def active_products(self) -> list[str]:
        return list(self.active)

    def warmed_entry_allowed(self, product: str) -> bool:
        del product
        return True

    def warmed(self, product: str) -> bool:
        del product
        return self.warmed_flag

    def next_trading_day(self) -> int:
        return self.next_day

    def position(self, strategy: str, product: str):
        del strategy, product
        return self.pos

    def atr(self, product: str, period: str, n: int = 20) -> float:
        del product, period, n
        return 10.0

    def risk_atr(self, product: str, period: str) -> float:
        del product, period
        return 10.0

    def price_tick(self, product: str) -> float:
        del product
        return 1.0

    def regime(self, product: str, theta: float) -> str:
        del product, theta
        return "UP"

    def adx_d(self, product: str) -> float:
        del product
        return 20.0

    def vol_ratio(self, product: str) -> float:
        del product
        return 1.0

    def term(self, product: str) -> float | None:
        del product
        return None


def bar_frame(closes: list[float], day: int = 20260112) -> pd.DataFrame:
    start = to_ns(datetime(2026, 1, 12, 9, 0))
    n = len(closes)
    return pd.DataFrame(
        {
            "datetime": [start + i * 3_600_000_000_000 for i in range(n)],
            "trading_day": [day] * n,
            "open": [value - 1.0 for value in closes],
            "high": [value + 1.0 for value in closes],
            "low": [value - 1.0 for value in closes],
            "close": closes,
            "volume": [100.0] * n,
            "open_oi": [1000.0] * n,
            "close_oi": [1000.0] * n,
            "contract": ["DCE.c2701"] * n,
            "atr": [10.0] * n,
        }
    )


def bar_of(frame: pd.DataFrame, index: int) -> Bar:
    row = frame.iloc[index]
    return Bar(
        product="c",
        period="1h",
        datetime=int(row["datetime"]),
        trading_day=int(row["trading_day"]),
        open=float(row["open"]),
        high=float(row["high"]),
        low=float(row["low"]),
        close=float(row["close"]),
        volume=int(row["volume"]),
        open_oi=int(row["open_oi"]),
        close_oi=int(row["close_oi"]),
        contract=str(row["contract"]),
    )


def market_daily(playbook: dict[str, float], count: int = 130) -> dict[str, pd.DataFrame]:
    """每个品种一条线性日线：`playbook[product]` 为期末价（起点 1000）。"""
    days = trading_days(count)
    out: dict[str, pd.DataFrame] = {}
    for product, last in playbook.items():
        closes = [1000.0 + (last - 1000.0) * index / (count - 1) for index in range(count)]
        out[product] = daily_frame(days, closes, contract=f"DCE.{product}2701")
    return out


def active_playbook() -> dict[str, float]:
    # 15 个 ACTIVE 品种：c 最强、m 最弱，其余横盘（std=0 → 不参与排名）
    playbook = {"c": 1200.0, "m": 800.0}
    for name in ["RM", "MA", "TA", "v", "bu", "rb", "FG", "SA", "hc", "eg", "pp", "l", "fu"]:
        playbook[name] = 1000.0
    return playbook


def test_only_week_end_ranks() -> None:
    ctx = FakeContext(market_daily(active_playbook()), bar_frame([1000.0] * 30))
    ctx.next_day = 20260108                     # 周四 → 非周末
    strategy = XSMomStrategy(CFG, "normal")
    strategy.on_day_end(ctx, 20260107)
    assert strategy._long == set() and strategy._short == set()
    ctx.next_day = 20260112                     # 周一 → 周五为周末
    strategy.on_day_end(ctx, 20260109)
    assert "c" in strategy._long and "m" in strategy._short


def test_min_active_blocks_new_candidates() -> None:
    playbook = dict(active_playbook())
    for name in list(playbook)[:6]:
        playbook.pop(name)                       # 9 个 < min_active（15）
    ctx = FakeContext(market_daily(playbook), bar_frame([1000.0] * 30))
    ctx.next_day = 20260112
    strategy = XSMomStrategy(CFG, "normal")
    strategy.on_day_end(ctx, 20260109)
    assert strategy._long == set() and strategy._short == set()


def test_ranking_respects_k_and_absolute_filters() -> None:
    playbook = active_playbook()
    playbook["RM"] = 1120.0                     # 第二名但动量低于 c
    ctx = FakeContext(market_daily(playbook), bar_frame([1000.0] * 30))
    ctx.next_day = 20260112
    strategy = XSMomStrategy(CFG, "normal")
    strategy.on_day_end(ctx, 20260109)
    assert strategy._long == {"c", "RM"}        # K = 2（normal）
    assert strategy._short == {"m"}
    assert set(strategy._long_rank[:2]) == {"c", "RM"}
    assert strategy._short_rank[0] == "m"


def test_entry_timing_risk_period_and_score() -> None:
    closes = [1000.0 + index for index in range(30)]
    frame = bar_frame(closes)
    ctx = FakeContext(market_daily(active_playbook()), frame)
    ctx.next_day = 20260112
    ctx.index = len(frame) - 1
    strategy = XSMomStrategy(CFG, "normal")
    strategy.on_day_end(ctx, 20260109)
    signals = strategy.on_bar(ctx, bar_of(frame, ctx.index))
    assert len(signals) == 1
    signal = signals[0]
    assert signal.direction == 1 and signal.risk_period == "h4"
    assert signal.atr == pytest.approx(10.0)
    assert signal.stop_dist == pytest.approx(20.0)          # 2 × ATR_r（未越界）
    assert signal.stop_price == pytest.approx(closes[-1] - 20.0)
    assert signal.score == pytest.approx(min(1.0, abs(strategy._momentum["c"]) / 2.0))
    assert "c" not in strategy._long                        # 候选已消费


def test_warmup_gate_blocks_entry() -> None:
    closes = [1000.0 + index for index in range(30)]
    frame = bar_frame(closes)
    ctx = FakeContext(market_daily(active_playbook()), frame)
    strategy = XSMomStrategy(CFG, "normal")
    strategy._long = {"c"}
    ctx.warmed_flag = False
    assert strategy.on_bar(ctx, bar_of(frame, len(frame) - 1)) == []


def test_rank_exit_scheduled_for_next_day() -> None:
    closes = [1000.0 + index for index in range(30)]
    frame = bar_frame(closes, day=20260112)
    ctx = FakeContext(market_daily(active_playbook()), frame)
    ctx.next_day = 20260112
    strategy = XSMomStrategy(CFG, "normal")
    strategy._long = {"c"}
    strategy._short = set()
    strategy._long_rank = ["RM", "TA"]          # c 跌出前 2K
    strategy._short_rank = ["m", "TA"]
    position = PositionState(
        product="c", symbol="DCE.c2701", strategy="E", scale="normal", direction=1, volume=1,
        entry_price=1000.0, entry_time=0, entry_trading_day=20260109, entry_atr=10.0,
        initial_stop=980.0, stop=980.0, risk_period="h4", ladder_step=None, ladder_stop=None,
        r_price=20.0, r_money=200.0, mfe_price=1000.0, mae_price=1000.0, bars_held=1,
        phase="INITIAL", phase_before_roll="", signal_id="E:c:1:1:ENTRY",
    )
    ctx.pos = position
    strategy._state("c")
    strategy._mark_exits(ctx, 2)                # 2K 退出：用已排名列表直接驱动
    assert strategy._state("c").pending_exit_day == 20260112
    signals = strategy.on_bar(ctx, bar_of(frame, len(frame) - 1))
    assert len(signals) == 1 and signals[0].kind == "EXIT" and signals[0].direction == 1
    assert strategy.on_bar(ctx, bar_of(frame, len(frame) - 1)) == []



def _run_entry(frame: pd.DataFrame) -> list:
    strategy = XSMomStrategy(CFG, "normal")
    strategy._long = {"c"}
    ctx = FakeContext({"c": daily_frame(trading_days(80), [1000.0] * 80)}, frame)
    out = []
    for index in range(30, len(frame)):
        ctx.index = index
        out.extend(strategy.on_bar(ctx, bar_of(frame, index)))
    return out


def test_truncation_invariance_of_entry_timing() -> None:
    closes = [1000.0 + (index % 7) for index in range(60)]
    frame = bar_frame(closes)
    full = _run_entry(frame)
    part = frame.iloc[:45]
    cut = _run_entry(part)
    want = [signal for signal in full if signal.bar_datetime <= int(part["datetime"].iloc[-1])]
    assert [(s.bar_datetime, s.direction) for s in cut] == [
        (s.bar_datetime, s.direction) for s in want
    ]


def test_shift_invariance_of_entry_timing() -> None:
    closes = [1000.0 + index for index in range(60)]
    frame = bar_frame(closes)
    shifted = frame.assign(
        open=frame["open"] + 500.0,
        high=frame["high"] + 500.0,
        low=frame["low"] + 500.0,
        close=frame["close"] + 500.0,
    )
    first = _run_entry(frame)
    second = _run_entry(shifted)
    assert len(first) == len(second) == 1
    assert first[0].direction == second[0].direction
    assert second[0].stop_price == pytest.approx(first[0].stop_price + 500.0)
    assert second[0].score == pytest.approx(first[0].score)


def test_scale_switch_keeps_candidate_state() -> None:
    strategy = XSMomStrategy(CFG, "normal")
    strategy._long = {"c"}
    strategy._momentum = {"c": 0.8}
    strategy.set_scale("conservative")
    assert strategy._long == {"c"} and strategy._momentum == {"c": 0.8}
    assert strategy.params["L"] == 60           # conservative 参数已替换


def test_roll_day_return_uses_new_contract_own_previous_close() -> None:
    import numpy as np

    days = trading_days(50)
    k = 28
    old_prices = [1000.0 + index for index in range(50)]
    new_prices = [2000.0 + index for index in range(50)]
    main_old = daily_frame(days[:k], old_prices[:k], contract="DCE.c2701")
    main_new = daily_frame(days[k:], new_prices[k:], contract="DCE.c2705")
    merged = pd.concat([main_old, main_new], ignore_index=True)
    new_own = daily_frame(days[k - 1 :], new_prices[k - 1 :], contract="DCE.c2705")
    ctx = FakeContext(
        {"c": merged},
        bar_frame([1000.0] * 30),
        contracts={"DCE.c2701": main_old, "DCE.c2705": new_own},
    )
    strategy = XSMomStrategy(CFG, "normal")
    mom = strategy._momentum_of(ctx, "c")
    closes = {
        "DCE.c2701": dict(zip(main_old["trading_day"], main_old["close"])),
        "DCE.c2705": dict(zip(new_own["trading_day"], new_own["close"])),
    }
    length = int(strategy.params["L"])
    window_days = list(merged["trading_day"])[-(length + 1):]
    window_contracts = list(merged["contract"])[-(length + 1):]
    returns = [
        closes[window_contracts[i]][window_days[i]] / closes[window_contracts[i]][window_days[i - 1]]
        - 1.0
        for i in range(1, length + 1)
    ]
    values = np.asarray(returns, dtype=float)
    expected = float(np.prod(1.0 + values) - 1.0) / (
        float(np.std(values, ddof=0)) * (length ** 0.5)
    )
    assert mom == pytest.approx(expected)

