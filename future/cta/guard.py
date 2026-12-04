"""账户风控状态机与净值单位记账（AccountGuard）。

设计 §4.4 资金档位与净值单位、§4.7 账户风控状态机；状态迁移与阈值全部来自 config，
不导入 tqsdk，时间与账户读数由调用方注入，便于回测复用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping

from cta.config import Config

NORMAL = "NORMAL"
CAUTION = "CAUTION"
HALT_NEW = "HALT_NEW"
FLATTEN = "FLATTEN"
LOCKED = "LOCKED"
STATES = (NORMAL, CAUTION, HALT_NEW, FLATTEN, LOCKED)

CONSERVATIVE = "conservative"


class AccountGuard:
    """净值单位、回撤状态机与附加风控规则（设计 §4.4、§4.7）。

    - 净值单位：初始 units = 本金，nav = equity / units；入金/出金按当时 nav 折算份额。
    - 回撤：dd = 1 − nav / peak_nav，触发 NORMAL → CAUTION → HALT_NEW → FLATTEN。
    - `HALT_NEW` 恢复时抬高 `halt_trigger`，避免在阈值附近反复进出（重新武装）。
    """

    def __init__(self, cfg: Config, *, capital: float = 30000.0) -> None:
        self._cfg = cfg
        self.capital = float(capital)
        self.units = float(capital)
        self.equity = float(capital)
        self.nav = 1.0
        self.peak_nav = 1.0
        self.dd = 0.0
        self.state = NORMAL
        self.halt_trigger = float(cfg.settings.guard.halt_dd)
        self.dd_resume = 0.0
        self.halt_days = 0
        self.shadow_r_since_halt = 0.0
        self.pre_balance: float | None = None
        self.day_flows = 0.0
        self.day_loss_locked = False
        self.risk_ratio = 0.0
        self.trading_day = 0
        self.strategy_losses: dict[str, int] = {}
        self.strategy_shadow_r: dict[str, float] = {}
        self.strategy_paused: set[str] = set()
        self.strategy_demoted: set[str] = set()
        self.reduce_queue: list[str] = []
        # 设计 §4.4 / §4.7：参考权益、风控峰值、回测复位
        self.equity_eod: list[float] = []
        self.equity_ref_value: float = float(capital)
        self.guard_peak_nav: float = 1.0
        self.guard_dd: float = 0.0
        self.locked_days = 0
        self.flatten_events: list[dict[str, object]] = []

    # -- 查询 ---------------------------------------------------------------
    def nav_value(self) -> float:
        return self.nav

    def drawdown(self) -> float:
        return self.dd

    def equity_ref(self) -> float:
        """最近一次日终计算的参考权益 `E_ref`（设计 §4.4），作用于下一交易日。"""
        return float(self.equity_ref_value if self.equity_ref_value > 0 else self.equity)

    def on_day_close(self, equity: float, *, trading_day: int = 0) -> float:
        """日终盯市：记录 `equity_eod` 并计算 `E_ref = min(当日, 近 N 日均值)`（设计 §4.4）。"""
        value = float(equity)
        self.equity_eod.append(value)
        days = max(1, int(self._cfg.settings.risk.equity_ref_days))
        if len(self.equity_eod) > days * 2:
            self.equity_eod = self.equity_eod[-days:]
        window = self.equity_eod[-days:]
        mean = sum(window) / len(window)
        self.equity_ref_value = min(value, mean)
        if trading_day:
            self.trading_day = int(trading_day)
        return self.equity_ref_value

    def forced_scale(self, default: str) -> str:
        """CAUTION 或策略降档时强制保守尺度（设计 §5.11）。"""
        if self.state == CAUTION:
            return CONSERVATIVE
        return default

    def allow_open(self) -> bool:
        if self.state not in (NORMAL, CAUTION):
            return False
        if self.day_loss_locked:
            return False
        return self.risk_ratio < float(self._cfg.settings.risk.risk_ratio_halt)

    def strategy_allowed(self, strategy: str) -> bool:
        return strategy not in self.strategy_paused

    def strategy_scale(self, strategy: str, default: str) -> str:
        if strategy in self.strategy_demoted or self.state == CAUTION:
            return CONSERVATIVE
        return default

    # -- 净值单位（§4.4） ---------------------------------------------------
    def on_deposit(self, amount: float) -> float:
        """入金 D：units += D / nav_before_deposit。"""
        if amount <= 0:
            return self.units
        before = self.nav if self.nav > 0 else 1.0
        self.units += float(amount) / before
        self.day_flows += float(amount)
        return self.units

    def on_withdraw(self, amount: float) -> float:
        """出金 W：units -= W / nav_before_withdraw。"""
        if amount <= 0:
            return self.units
        before = self.nav if self.nav > 0 else 1.0
        self.units = max(1e-9, self.units - float(amount) / before)
        self.day_flows -= float(amount)
        return self.units

    def on_equity(self, equity: float, *, available: float | None = None) -> str:
        """更新权益 → nav → 回撤 → 状态迁移（设计 §4.4、§4.7）。

        状态机与 FLATTEN 一律按风控峰值 `guard_peak_nav` 计算的回撤判定；绩效统计用 `peak_nav`。
        """
        del available  # 可用资金只用于风控第 15 项，不参与净值
        self.equity = float(equity)
        self.nav = float(equity) / self.units if self.units > 0 else 0.0
        self.peak_nav = max(self.peak_nav, self.nav)
        self.dd = 0.0 if self.peak_nav <= 0 else max(0.0, 1.0 - self.nav / self.peak_nav)
        self.guard_peak_nav = max(self.guard_peak_nav, self.nav)
        self.guard_dd = (
            0.0 if self.guard_peak_nav <= 0 else max(0.0, 1.0 - self.nav / self.guard_peak_nav)
        )
        self._check_day_loss(float(equity))
        self._transition()
        return self.state

    def _check_day_loss(self, equity: float) -> None:
        """单日亏损：当日权益较 pre_balance（扣除当日出入金）下降 ≥ daily_loss_pct。"""
        if self.pre_balance is None or self.pre_balance <= 0:
            return
        net = equity - self.day_flows
        drop = (self.pre_balance - net) / self.pre_balance
        if drop >= float(self._cfg.settings.risk.daily_loss_pct):
            self.day_loss_locked = True

    # -- 状态迁移（§4.7） ---------------------------------------------------
    def _transition(self) -> None:
        guard = self._cfg.settings.guard
        dd = self.guard_dd
        if self.state in (FLATTEN, LOCKED):
            return
        if dd >= float(guard.flatten_dd):  # 18% 始终按峰值绝对计算
            self.state = FLATTEN
            return
        if self.state == HALT_NEW:
            cooled = self.halt_days >= int(guard.halt_cooldown_days)
            if cooled and self.shadow_r_since_halt > 0.0:
                self._resume_from_halt()
            return
        if dd >= self.halt_trigger:
            self.state = HALT_NEW
            self.halt_days = 0
            self.shadow_r_since_halt = 0.0
            return
        if dd >= float(guard.caution_dd):
            self.state = CAUTION
        elif self.state == CAUTION and dd < float(guard.recover_dd):
            self.state = NORMAL
            self.halt_trigger = float(guard.halt_dd)

    def _resume_from_halt(self) -> None:
        """HALT_NEW → CAUTION：记录 dd_resume 并抬高 halt_trigger（重新武装）。"""
        guard = self._cfg.settings.guard
        self.state = CAUTION
        self.dd_resume = self.guard_dd
        self.halt_trigger = max(
            float(guard.halt_dd), self.guard_dd + float(guard.halt_rearm_extra_dd)
        )
        self.halt_days = 0
        self.shadow_r_since_halt = 0.0

    def manual_resume(self) -> str:
        """人工恢复：HALT_NEW → CAUTION（同样抬高 halt_trigger）。"""
        if self.state == HALT_NEW:
            self._resume_from_halt()
        return self.state

    def manual_flatten(self) -> str:
        """人工清仓：任意状态 → FLATTEN。"""
        self.state = FLATTEN
        return self.state

    def on_flat_done(self) -> str:
        """全部平仓完成 → LOCKED。"""
        if self.state == FLATTEN:
            self.state = LOCKED
        return self.state

    def manual_reset(self) -> str:
        """人工复位：LOCKED → CAUTION；风控峰值置为当时净值（设计 §4.7）。"""
        if self.state == LOCKED:
            self.state = CAUTION
            self.halt_trigger = float(self._cfg.settings.guard.halt_dd)
            self.guard_peak_nav = self.nav
            self.guard_dd = 0.0
            self.locked_days = 0
        return self.state

    def _sim_reset(self) -> str:
        """回测模拟人工复位：LOCKED 持续 `bt_lock_days` 后回到 CAUTION（设计 §4.7）。"""
        self.state = CAUTION
        self.guard_peak_nav = self.nav
        self.guard_dd = 0.0
        self.halt_trigger = float(self._cfg.settings.guard.halt_dd)
        self.dd_resume = 0.0
        self.locked_days = 0
        self.flatten_events.append(
            {"trading_day": int(self.trading_day), "nav": float(self.nav), "reason": "SIM_RESET"}
        )
        return self.state

    def on_new_day(self, pre_balance: float, *, trading_day: int = 0) -> None:
        """交易日切换（夜盘开始）：重置当日出入金与单日亏损锁定；冷却与 LOCKED 计时累加。"""
        self.pre_balance = float(pre_balance)
        self.day_flows = 0.0
        self.day_loss_locked = False
        if trading_day:
            self.trading_day = int(trading_day)
        if self.state == LOCKED:
            self.locked_days += 1
            if self.locked_days >= int(self._cfg.settings.guard.bt_lock_days):
                self._sim_reset()
        if self.state == HALT_NEW:
            self.halt_days += 1

    # -- 附加风控规则（§4.7） -----------------------------------------------
    def on_risk_ratio(self, value: float) -> float:
        """保证金风险度读数（`account.risk_ratio`）。"""
        self.risk_ratio = float(value)
        return self.risk_ratio

    def on_shadow_result(self, r_multiple: float) -> float:
        """HALT_NEW 期间影子账本累计 R（用于冷却期后自动恢复，设计 §4.7）。"""
        if self.state == HALT_NEW:
            self.shadow_r_since_halt += float(r_multiple)
        return self.shadow_r_since_halt

    def reduce_targets(self, positions: Mapping[str, tuple[float, float]]) -> list[str]:
        """风险度 ≥ 80% 时按浮亏从大到小给出平仓顺序，直至 < 60%（设计 §4.7）。"""
        risk = self._cfg.settings.risk
        self.reduce_queue = []
        if self.risk_ratio < float(risk.risk_ratio_reduce) or self.equity <= 0:
            return []
        ordered = sorted(positions.items(), key=lambda item: float(item[1][0]))
        margin = sum(float(item[1]) for item in positions.values())
        for product, (_pnl, position_margin) in ordered:
            if self.equity <= 0 or margin / self.equity < float(risk.risk_ratio_halt):
                break
            self.reduce_queue.append(product)
            margin -= float(position_margin)
        return list(self.reduce_queue)

    def on_trade_result(self, strategy: str, r_multiple: float, *, shadow: bool = False) -> None:
        """策略连亏降档与暂停（设计 §4.7）：4 笔降档、6 笔暂停、影子 +2R 恢复。"""
        guard = self._cfg.settings.guard
        if shadow:
            if strategy in self.strategy_paused:
                total = self.strategy_shadow_r.get(strategy, 0.0) + float(r_multiple)
                self.strategy_shadow_r[strategy] = total
                if total >= float(guard.strategy_resume_shadow_r):
                    self.strategy_paused.discard(strategy)
                    self.strategy_shadow_r[strategy] = 0.0
            return
        if float(r_multiple) < 0:
            losses = self.strategy_losses.get(strategy, 0) + 1
            self.strategy_losses[strategy] = losses
            if losses >= int(guard.strategy_loss_demote):
                self.strategy_demoted.add(strategy)
            if losses >= int(guard.strategy_loss_pause):
                self.strategy_paused.add(strategy)
                self.strategy_shadow_r[strategy] = 0.0
            return
        self.strategy_losses[strategy] = 0
        self.on_new_high()

    def on_new_high(self) -> None:
        """净值新高：解除策略降档（设计 §5.11）。"""
        if self.nav >= self.peak_nav - 1e-12:
            self.strategy_demoted.clear()

    # -- 持久化 -------------------------------------------------------------
    def shadow_r_total(self, strategy: str) -> float:
        """策略暂停期间影子账本累计 R（设计 §4.7 的恢复口径）。"""
        return float(self.strategy_shadow_r.get(strategy, 0.0))

    def snapshot(self) -> dict[str, object]:
        """写入 state.json 的字段（设计 §6.3）。"""
        return {
            "state": self.state,
            "nav": self.nav,
            "peak_nav": self.peak_nav,
            "dd": self.dd,
            "guard_peak_nav": self.guard_peak_nav,
            "guard_dd": self.guard_dd,
            "equity_ref": self.equity_ref(),
            "halt_trigger": self.halt_trigger,
            "dd_resume": self.dd_resume,
            "halt_days": self.halt_days,
            "locked_days": self.locked_days,
            "units": self.units,
            "capital": self.capital,
            "risk_ratio": self.risk_ratio,
            "day_loss_locked": self.day_loss_locked,
            "strategy_losses": dict(self.strategy_losses),
            "strategy_paused": sorted(self.strategy_paused),
            "strategy_demoted": sorted(self.strategy_demoted),
            "flatten_events": list(self.flatten_events),
        }


