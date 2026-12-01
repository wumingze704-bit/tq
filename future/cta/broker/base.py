"""Broker 抽象：下单意图 → 成交回报（设计 §2.1 运行模式、§6.1、§7.1）。

回测（`SimBroker`）与实盘（`TqBroker`）只替换撮合端，策略、组合、风控与止损代码完全共用
（设计 §7.1 第 1 段）。本模块纯逻辑，不导入 tqsdk。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from cta.models import OrderIntent


@dataclass(frozen=True)
class ContractSpec:
    """交易标的静态口径（设计 §2.6：成交、保证金与手续费一律用具体合约真实价格）。"""

    symbol: str
    price_tick: float
    multiplier: float


class Broker(ABC):
    """撮合端接口（设计 §6.1 订单状态机、§7.1 撮合规则）。"""

    @abstractmethod
    def submit(self, intent: OrderIntent, *, atr: float = 0.0) -> str:
        """登记一笔委托意图（尚未成交），返回 `order_id`。"""

    @abstractmethod
    def pending_intents(self) -> list[OrderIntent]:
        """尚未成交的意图（按提交顺序）。"""

    @abstractmethod
    def cancel(self, intent_id: str) -> bool:
        """撤销尚未成交的意图；返回是否撤到（已成交返回 False）。"""

