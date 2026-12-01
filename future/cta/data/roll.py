"""换月表、加法前复权序列与持仓换月计划（RollMap、roll_plan）。

设计 §3.5 换月表与前复权序列、§6.2 主力自动换月、§7.1「换月」。前复权只用 `trading_day ≤ E` 的换月记录，
E 之前最新一段保持真实价格（§3.5 第 8 条）；价格域划分见 §3.5 第 7 条。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Sequence

import numpy as np
import pandas as pd

from cta.data.store import KlineStore, empty_frame, ADJUSTED_COLUMNS
from cta.models import RollEvent, RollPlan


@dataclass(frozen=True)
class RollConfig:
    """换月判定参数（设计 §6.2，来自 settings.toml [roll]）。"""

    oi_ratio: float
    confirm_days: int


def exchange_of(contract: str) -> str:
    """具体合约代码 → 交易所前缀（`"CZCE.FG509"` → `"CZCE"`）。"""
    head, _, _ = str(contract).partition(".")
    if not head:
        raise ValueError(f"合约代码非法：{contract!r}")
    return head


def main_symbol(product: str, exchange: str) -> str:
    """主连代码（设计 §3.2）：只能看不能下单（规则页 K6）。"""
    return f"KQ.m@{exchange}.{product}"


def index_symbol(product: str, exchange: str) -> str:
    """指数代码（设计 §3.5 第 6 条复权校验用）。"""
    return f"KQ.i@{exchange}.{product}"



class RollMap:
    """换月表与前复权序列（设计 §3.5、§3.9）。复权一律由原始数据重算，不读 `adjusted/` 缓存。"""

    def __init__(self, store: KlineStore, exchange: str | None = None) -> None:
        self.store = store
        self._exchange = exchange

    # -- 换月表 ---------------------------------------------------------------
    def exchange_for(self, product: str) -> str:
        if self._exchange:
            return self._exchange
        rolls = self.store.load_rolls(product)
        if rolls.empty:
            raise ValueError(f"{product} 缺少换月表，无法推断交易所")
        return exchange_of(str(rolls["contract"].iloc[-1]))

    def main_symbol(self, product: str) -> str:
        return main_symbol(product, self.exchange_for(product))

    def rolls(self, product: str, end: int | None = None) -> pd.DataFrame:
        """换月表，只保留 `trading_day ≤ end` 的记录（设计 §3.5 第 8 条）。"""
        frame = self.store.load_rolls(product)
        if frame.empty or end is None:
            return frame
        return frame[frame["trading_day"] <= int(end)].reset_index(drop=True)

    def main_contract(self, product: str, trading_day: int) -> str:
        """某交易日的主力合约：换月表中 `trading_day ≤ day` 的最后一条（无记录时返回空串）。"""
        frame = self.store.load_rolls(product)
        if frame.empty:
            return ""
        usable = frame[frame["trading_day"] <= int(trading_day)]
        source = usable if not usable.empty else frame.iloc[[0]]
        return str(source["contract"].iloc[-1])

    def on_daily_close(self, product: str, underlying: str, trading_day: int) -> RollEvent | None:
        """日终把当日主力合约写入换月表；主力变化时返回 `RollEvent`（设计 §3.5 第 1、3 条）。"""
        frame = self.store.load_rolls(product)
        if frame.empty:
            new_row = pd.DataFrame({"trading_day": [int(trading_day)], "contract": [str(underlying)]})
            self.store.save_rolls(product, new_row)
            return None
        previous = str(frame["contract"].iloc[-1])
        if previous == str(underlying):
            return None
        gap = self.gap_between(previous, str(underlying), int(trading_day))
        new_row = pd.DataFrame({"trading_day": [int(trading_day)], "contract": [str(underlying)]})
        self.store.save_rolls(product, pd.concat([frame, new_row], ignore_index=True))
        return RollEvent(product=product, trading_day=int(trading_day), old=previous, new=str(underlying), gap=gap)

    # -- 价差与前复权 ---------------------------------------------------------
    def last_close_before(self, contract: str, trading_day: int, period: str = "1h") -> float | None:
        """该合约在 `trading_day` 之前最后一根有成交 1H 的收盘价（设计 §3.5 第 3 条）。"""
        series = self.store.load(contract, period)
        if series.empty:
            return None
        usable = series[(series["trading_day"] < int(trading_day)) & (series["volume"] > 0)]
        if usable.empty:
            return None
        return float(usable["close"].iloc[-1])

    def gap_between(self, old: str, new: str, trading_day: int, period: str = "1h") -> float:
        """换月日价差 `gap = close_Y − close_X`，两者均取 d 的前一交易日及之前最后一根有成交 1H。"""
        old_close = self.last_close_before(old, trading_day, period)
        new_close = self.last_close_before(new, trading_day, period)
        if old_close is None or new_close is None:
            return 0.0
        return float(new_close - old_close)

    def _roll_gaps(self, product: str, end: int | None, period: str) -> list[tuple[int, float]]:
        """返回 [(换月交易日, gap)]，只用 `trading_day ≤ end` 的记录（锚点性质由此保证）。"""
        frame = self.rolls(product, end)
        out: list[tuple[int, float]] = []
        previous: str | None = None
        for _, row in frame.iterrows():
            day, contract = int(row["trading_day"]), str(row["contract"])
            if previous is not None and contract != previous:
                out.append((day, self.gap_between(previous, contract, day, period)))
            previous = contract
        return out


    def adjusted(self, product: str, period: str = "1h", end: int | None = None) -> pd.DataFrame:
        """加法前复权主连序列（设计 §3.5 第 2、3、8 条）。

        由 `data/kline/<period>/KQ.m@<交易所>.<品种>.csv` 与换月表重算：`trading_day ≤ E` 的换月记录的 gap
        累加到该换月日之前的全部行；E 之前最新一段保持真实价格（`adj = 0`）。返回列含 `contract`、`adj`。
        """
        rolls = self.rolls(product, end)
        frame = self.store.load(self.main_symbol(product), period, end=end)
        if frame.empty:
            return empty_frame(ADJUSTED_COLUMNS)
        frame = frame.reset_index(drop=True).copy()
        frame["contract"] = self.contract_series(product, frame["trading_day"], rolls)
        gaps = self._roll_gaps(product, end, period)
        adj = np.zeros(len(frame), dtype=float)
        days = frame["trading_day"].to_numpy(dtype="int64")
        for roll_day, gap in gaps:
            adj += np.where(days < roll_day, gap, 0.0)
        frame["adj"] = adj
        for column in ("open", "high", "low", "close"):
            frame[column] = frame[column].astype(float) + adj
        return frame.loc[:, [c for c in ADJUSTED_COLUMNS if c in frame.columns]]

    def contract_series(
        self, product: str, trading_days: Iterable[int], rolls: pd.DataFrame | None = None
    ) -> list[str]:
        """每根 K 线所属具体合约：换月表中 `trading_day ≤ 当日` 的最后一条（夜盘起即属新合约，§3.5 第 1 条）。"""
        frame = self.store.load_rolls(product) if rolls is None else rolls
        if frame.empty:
            return ["" for _ in trading_days]
        days = frame["trading_day"].to_numpy(dtype="int64")
        contracts = frame["contract"].astype(str).to_numpy()
        out: list[str] = []
        for day in trading_days:
            index = int(np.searchsorted(days, int(day), side="right")) - 1
            out.append(str(contracts[index]) if index >= 0 else str(contracts[0]))
        return out

    # -- 校验与真实收益率 -----------------------------------------------------
    def adjusted_consistency(self, product: str, period: str = "1h", end: int | None = None) -> float:
        """逐行校验 `复权价 − adj == 具体合约真实价`，返回最大误差（跳），见设计 §3.5 第 7 条。"""
        from cta.data.bars import check_adjusted_consistency

        adjusted = self.adjusted(product, period, end)
        if adjusted.empty:
            return 0.0
        meta = self.store.load_contracts()
        worst = 0.0
        for contract in sorted({str(name) for name in adjusted["contract"].unique() if str(name)}):
            real = self.store.load(contract, period, end=end)
            if real.empty:
                continue
            real = real[real["volume"] > 0]  # 无成交行不参与价格校验（设计 §3.7 零成交口径）
            if real.empty:
                continue
            tick = float(meta.get(contract, {}).get("price_tick", 0) or 0)
            if tick <= 0:
                worst = float("inf")
                continue
            worst = max(worst, check_adjusted_consistency(adjusted[adjusted["contract"] == contract], real, price_tick=tick))
        return worst

    def real_daily_returns(self, product: str, period: str = "1d", end: int | None = None) -> pd.Series:
        """真实价格日收益率（设计 §3.5 第 6 条）：同一合约内 `close/prev_close − 1`，换月日取新合约自身前收。"""
        rolls = self.rolls(product, end)
        main = self.store.load(self.main_symbol(product), period, end=end)
        if main.empty:
            return pd.Series(dtype="float64")
        main = main.reset_index(drop=True)
        contracts = self.contract_series(product, main["trading_day"], rolls)
        out: dict[int, float] = {}
        cache: dict[str, pd.DataFrame] = {}
        for day, contract in zip(main["trading_day"].astype("int64"), contracts):
            if not contract:
                continue
            if contract not in cache:
                cache[contract] = self.store.load(contract, period, end=end)
            series = cache[contract]
            if series.empty:
                continue
            usable = series[series["trading_day"] <= int(day)]
            if len(usable) < 2:
                continue
            last = float(usable["close"].iloc[-1])
            prev = float(usable["close"].iloc[-2])
            if prev > 0:
                out[int(day)] = last / prev - 1.0
        result = pd.Series(out, dtype="float64")
        result.index.name = "trading_day"
        return result.sort_index()




def roll_plan(
    product: str,
    trading_day: int,
    held_contract: str,
    main_contract: str,
    daily_oi: Callable[[str, int], int | None],
    forced_day: int,
    cfg: RollConfig,
    *,
    prev_day: Callable[[int], int] | None = None,
    next_day: Callable[[int], int] | None = None,
    candidates: Sequence[str] = (),
    expiry: Callable[[str], int | None] | None = None,
) -> RollPlan | None:
    """持仓换月判定（设计 §6.2、§3.9；回测与实盘共用同一纯函数）。

    - 常规：`main_contract ≠ held_contract` 且 `close_oi_new ≥ oi_ratio × close_oi_old` 在 d 与之前的
      `confirm_days − 1` 个交易日均成立 → 生成计划，`forced = False`。
    - 强制：`trading_day ≥ forced_day` → 必须换月或离场；主力和持仓相同时取"到期晚于持仓合约中前一交易日
      `close_oi` 最大者"（需传入 `candidates` 与 `expiry`，见设计 §6.2 强制期限）。

    `daily_oi(contract, day)` 返回该合约该交易日日线 `close_oi`；`prev_day` / `next_day` 默认按 ±1 自然日，
    实盘与回测传入交易日历以跨周末与节假日。计划的执行日为 d 之后第一个交易日（§6.2 执行行）。
    """
    back = prev_day or (lambda day: day - 1)
    forward = next_day or (lambda day: day + 1)

    def qualifies(new_contract: str) -> bool:
        for step in range(max(int(cfg.confirm_days), 1)):
            day = _walk_back(back, trading_day, step)
            oi_new = daily_oi(new_contract, day)
            oi_old = daily_oi(held_contract, day)
            if oi_new is None or oi_old is None:
                return False
            if float(oi_new) < float(cfg.oi_ratio) * float(oi_old):
                return False
        return True

    forced = int(trading_day) >= int(forced_day)
    if forced:
        target = main_contract if main_contract and main_contract != held_contract else None
        if target is None:
            target = _far_contract(held_contract, candidates, expiry, daily_oi, back(trading_day))
        if not target or target == held_contract:
            return None
        return RollPlan(
            product=product,
            decided_day=int(trading_day),
            execute_day=int(forward(trading_day)),
            old=held_contract,
            new=str(target),
            forced=True,
        )

    if not main_contract or main_contract == held_contract:
        return None
    if not qualifies(main_contract):
        return None
    return RollPlan(
        product=product,
        decided_day=int(trading_day),
        execute_day=int(forward(trading_day)),
        old=held_contract,
        new=str(main_contract),
        forced=False,
    )


def _walk_back(prev_day: Callable[[int], int], trading_day: int, steps: int) -> int:
    day = int(trading_day)
    for _ in range(steps):
        day = int(prev_day(day))
    return day


def _far_contract(
    held_contract: str,
    candidates: Sequence[str],
    expiry: Callable[[str], int | None] | None,
    daily_oi: Callable[[str, int], int | None],
    day: int,
) -> str | None:
    """强制换月且主力未变时：到期晚于持仓合约的候选里取前一交易日 `close_oi` 最大者（设计 §6.2）。"""
    if not candidates:
        return None
    held_expiry = None if expiry is None else expiry(held_contract)
    best: tuple[float, str] | None = None
    for contract in candidates:
        if contract == held_contract:
            continue
        if expiry is not None:
            contract_expiry = expiry(contract)
            if contract_expiry is None:
                continue
            if held_expiry is not None and contract_expiry <= held_expiry:
                continue
        oi = daily_oi(contract, int(day))
        if oi is None:
            continue
        if best is None or float(oi) > best[0]:
            best = (float(oi), str(contract))
    return None if best is None else best[1]

