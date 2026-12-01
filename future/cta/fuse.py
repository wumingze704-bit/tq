"""异常熔断（CircuitBreaker）：断线、数据陈旧、废单、报撤单频率与价格异常。

设计 §4.8 异常熔断。时间与交易日由调用方注入（float 秒 + YYYYMMDD），不导入 tqsdk。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from cta.config import Config

DISCONNECTED = "DISCONNECTED"
DATA_STALE = "DATA_STALE"
ORDER_REJECT = "ORDER_REJECT"
POSITION_MISMATCH = "POSITION_MISMATCH"
PRICE_SPIKE = "PRICE_SPIKE"
ORDER_RATE = "ORDER_RATE"
EXCEPTION = "EXCEPTION"
FUSE_TYPES = (DISCONNECTED, DATA_STALE, ORDER_REJECT, POSITION_MISMATCH,
              PRICE_SPIKE, ORDER_RATE, EXCEPTION)


@dataclass
class CircuitBreaker:
    """七种熔断的状态机（设计 §4.8）。

    - `allow_open(product)` 综合全局熔断与单品种熔断给出结论。
    - 平仓与止损委托不经过 `on_open_order` / `on_open_cancel`，因此不计入 ORDER_RATE。
    """

    cfg: Config
    alert: Callable[[str, str], None] | None = None
    global_blocks: dict[str, str] = field(default_factory=dict)
    product_blocks: dict[str, dict[str, str]] = field(default_factory=dict)
    exceptional: bool = False
    last_update_at: float | None = None
    last_quote_at: dict[str, float] = field(default_factory=dict)
    _rejects: dict[str, int] = field(default_factory=dict)
    _open_orders: dict[str, int] = field(default_factory=dict)
    _open_cancels: dict[str, int] = field(default_factory=dict)
    _spike_bars: dict[str, int] = field(default_factory=dict)
    _disconnected_at: float | None = None

    # -- 通知 ---------------------------------------------------------------
    def _notify(self, level: str, message: str) -> None:
        if self.alert is not None:
            self.alert(level, message)

    def _block_global(self, fuse: str, message: str, level: str = "CRITICAL") -> None:
        self.global_blocks[fuse] = message
        self._notify(level, f"{fuse} {message}")

    def _block_product(self, product: str, fuse: str, message: str, level: str = "CRITICAL") -> None:
        self.product_blocks.setdefault(product, {})[fuse] = message
        self._notify(level, f"{fuse} {product} {message}")

    def _clear_product(self, product: str, fuse: str) -> None:
        self.product_blocks.get(product, {}).pop(fuse, None)
        if not self.product_blocks.get(product):
            self.product_blocks.pop(product, None)

    # -- 心跳与数据 ---------------------------------------------------------
    def on_update(self, now: float) -> None:
        """收到任意更新：断线状态需连续 `disconnect_recover_seconds` 正常更新后才解除。"""
        recover = float(self.cfg.settings.fuse.disconnect_recover_seconds)
        if DISCONNECTED in self.global_blocks and self._disconnected_at is not None:
            if float(now) - float(self._disconnected_at) >= recover:
                self.global_blocks.pop(DISCONNECTED, None)
                self._disconnected_at = None
        self.last_update_at = float(now)

    def on_quote(self, product: str, now: float) -> None:
        """单品种报价更新：解除 DATA_STALE。"""
        self.last_quote_at[product] = float(now)
        self._clear_product(product, DATA_STALE)

    def on_tick(self, now: float, *, in_session: bool = True) -> None:
        """心跳检查：断线与数据陈旧（维护时段由调用方传入 in_session=False）。"""
        fuse = self.cfg.settings.fuse
        if not in_session:
            return
        if self.last_update_at is not None:
            silent = float(now) - float(self.last_update_at)
            if silent >= float(fuse.disconnect_seconds):
                if DISCONNECTED not in self.global_blocks:
                    self._disconnected_at = float(now)
                    self._block_global(DISCONNECTED, f"{silent:.0f}s 无更新")
        for product, last in list(self.last_quote_at.items()):
            stale = float(now) - float(last)
            if stale >= float(fuse.stale_seconds):
                self._block_product(product, DATA_STALE, f"{stale:.0f}s 无报价", level="WARN")

    # -- 单根 K 线 ----------------------------------------------------------
    def on_bar(self, product: str, high: float, low: float, atr: float, *, in_session: bool = True) -> bool:
        """价格异常：单根 1H 振幅 > spike_atr × ATR → 本根及下一根禁止开仓。"""
        fuse = self.cfg.settings.fuse
        amplitude = float(high) - float(low)
        if in_session and float(atr) > 0 and amplitude > float(fuse.spike_atr) * float(atr):
            self._spike_bars[product] = 2  # 本根及下一根
            self._block_product(product, PRICE_SPIKE, f"振幅 {amplitude:.2f}")
            return True
        left = self._spike_bars.get(product, 0)
        if left > 0:
            self._spike_bars[product] = left - 1
            if left - 1 <= 0:
                self._clear_product(product, PRICE_SPIKE)
        return False

    # -- 委托质量 -----------------------------------------------------------
    def on_reject(self, product: str, *, trading_day: int = 0) -> None:
        """废单：同品种连续 reject_limit 次 → 该品种当日禁止开仓（次日解除）。"""
        fuse = self.cfg.settings.fuse
        self._rejects[product] = self._rejects.get(product, 0) + 1
        if self._rejects[product] >= int(fuse.reject_limit):
            self._block_product(product, ORDER_REJECT, f"连续 {self._rejects[product]} 次废单")

    def on_accept(self, product: str) -> None:
        """报单被接受：连续废单计数复位。"""
        self._rejects[product] = 0

    def on_open_order(self, product: str) -> None:
        """开仓报单计数（平仓与止损委托不调用）。"""
        fuse = self.cfg.settings.fuse
        count = self._open_orders.get(product, 0) + 1
        self._open_orders[product] = count
        if count > int(fuse.open_order_limit):
            self._block_product(product, ORDER_RATE, f"开仓报单 {count} 次")

    def on_open_cancel(self, product: str) -> None:
        """开仓撤单计数（平仓与止损委托不调用）。"""
        fuse = self.cfg.settings.fuse
        count = self._open_cancels.get(product, 0) + 1
        self._open_cancels[product] = count
        if count > int(fuse.open_cancel_limit):
            self._block_product(product, ORDER_RATE, f"开仓撤单 {count} 次")

    def on_order(self, product: str, *, action: str = "OPEN") -> None:
        """报单计数入口：只有开仓计入 ORDER_RATE（设计 §4.8）。"""
        if str(action).upper() == "OPEN":
            self.on_open_order(product)

    def on_cancel(self, product: str, *, action: str = "OPEN") -> None:
        """撤单计数入口：只有开仓撤单计入 ORDER_RATE。"""
        if str(action).upper() == "OPEN":
            self.on_open_cancel(product)

    def on_new_day(self, trading_day: int) -> None:
        """次日自动解除 ORDER_REJECT 与 ORDER_RATE。"""
        del trading_day
        self._rejects.clear()
        self._open_orders.clear()
        self._open_cancels.clear()
        for product in list(self.product_blocks):
            self._clear_product(product, ORDER_REJECT)
            self._clear_product(product, ORDER_RATE)

    # -- 对账与异常 ---------------------------------------------------------
    def on_position_mismatch(self, detail: str = "") -> None:
        """柜台持仓与本地状态不一致 → 全局禁止开仓，等待对账完成。"""
        self._block_global(POSITION_MISMATCH, detail or "持仓不一致")

    def on_reconcile_done(self) -> None:
        """对账完成 → 解除 POSITION_MISMATCH。"""
        self.global_blocks.pop(POSITION_MISMATCH, None)

    def on_exception(self, detail: str = "") -> None:
        """主循环未捕获异常：写状态、告警后退出（重启对账完成后解除）。"""
        self.exceptional = True
        self._block_global(EXCEPTION, detail or "未捕获异常")

    def on_restart_reconciled(self) -> None:
        self.global_blocks.pop(EXCEPTION, None)
        self.exceptional = False

    # -- 查询 ---------------------------------------------------------------
    def allow_open(self, product: str) -> bool:
        if self.global_blocks:
            return False
        return not self.product_blocks.get(product)

    def active_types(self) -> dict[str, str]:
        """当前激活的熔断：类型 → 说明（写入 state.json 与告警）。"""
        active = dict(self.global_blocks)
        for product, blocks in self.product_blocks.items():
            for fuse, message in blocks.items():
                active[f"{fuse}:{product}"] = message
        return active


