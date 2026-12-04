"""手续费、滑点与惩罚项（设计 §7.2）。

三种情景（基准 / 压力 / 极端）只改变滑点倍数与手续费倍数；每个品种的手续费口径（`per_lot` / `ratio`）、
平今判定（按交易日，不按自然日）、`roundtrip_fee` 取最坏，以及费率缺失时回退到快照 `contracts.json` 的
`commission` / `margin` 并标注来源，都在本模块内完成。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping

from cta.config import CostProductCfg, CostsConfig

#: 情景名（设计 §7.2 表格）。
SCENARIOS: tuple[str, ...] = ("base", "stress", "extreme")

#: 手续费与保证金率的来源标注（写入 run 的 meta.json）。
SOURCE_CONFIG = "config"
SOURCE_BROKER = "broker_rule"
SOURCE_BROKER_NO_EXCHANGE = "broker_rule_no_exchange"
SOURCE_QUOTE_COMMISSION = "quote_commission"
SOURCE_QUOTE_MARGIN = "quote_margin"


def _is_nan(value: float) -> bool:
    return value != value


@dataclass(frozen=True)
class CostBreakdown:
    """一次成交的成本明细（设计 §7.2）：成交价、手续费与来源。"""

    price: float
    commission: float
    fee_source: str


class CostModel:
    """按情景计算滑点、手续费与保证金率（设计 §7.2）。"""

    def __init__(
        self,
        cfg: CostsConfig,
        scenario: str,
        contracts: Mapping[str, Mapping[str, object]] | None = None,
    ) -> None:
        if scenario not in SCENARIOS:
            raise ValueError(f"情景 {scenario!r} 不在设计 §7.2 的三种情景内")
        if scenario not in cfg.scenarios:
            raise ValueError(f"配置缺少情景 {scenario!r}，已有 {sorted(cfg.scenarios)}")
        self.cfg = cfg
        self.scenario = scenario
        self.contracts = dict(contracts or {})
        self._fee_source = SOURCE_CONFIG
        self._margin_source = SOURCE_CONFIG
        self._current_cache: dict[str, str] = {}

    def _product_of(self, symbol: str) -> str:
        """合约代码 → 品种代码（`DCE.c2205` → `c`，`CZCE.FG509` → `FG`）。"""
        text = str(symbol)
        if "." not in text:
            return ""
        code = text.split(".", 1)[1]
        letters = ""
        for char in code:
            if not char.isalpha():
                break
            letters += char
        return letters

    def _current_symbol(self, symbol: str) -> str:
        """该品种当前上市合约（设计 §7.2：交易所标准取快照中当前主力，历史合约用其反算）。

        优先未到期、快照含 `margin` / `commission` 的最近到期合约；找不到返回空字符串。
        """
        product = self._product_of(symbol)
        if not product:
            return ""
        key = product.lower()
        if key in self._current_cache:
            return self._current_cache[key]
        best, best_expire = "", math.inf
        for name, item in self.contracts.items():
            if self._product_of(name).lower() != key or not isinstance(item, Mapping):
                continue
            if bool(item.get("expired")):
                continue
            if self._quote_value(name, "margin") is None and self._quote_value(name, "commission") is None:
                continue
            expire = self._quote_value(name, "expire_datetime")
            if expire is None:
                continue
            if float(expire) < best_expire:
                best, best_expire = str(name), float(expire)
        self._current_cache[key] = best
        return best

    # -- 场景倍数 -------------------------------------------------------------
    @property
    def slip_mult(self) -> float:
        return float(self.cfg.scenarios[self.scenario].slip_mult)

    @property
    def fee_mult(self) -> float:
        return float(self.cfg.scenarios[self.scenario].fee_mult)

    @property
    def fee_source(self) -> str:
        """手续费来源：全部取自配置为 `config`，任一品种回退快照则为 `quote_commission`。"""
        return self._fee_source

    @property
    def margin_source(self) -> str:
        """保证金率来源：同 `fee_source`，回退快照时为 `quote_margin`。"""
        return self._margin_source

    # -- 滑点 -----------------------------------------------------------------
    def slip_ticks(self, kind: str, *, session_open: bool = False, ticks: float = 1.0) -> float:
        """滑点跳数（设计 §7.1「成交」、§7.2 表格）。

        `kind`：`entry`（开仓）、`exit`（策略平仓 / 时间止损）、`stop`（止损）。时段首根的开仓额外加
        `slip_session_open_extra` 跳。结果 = 基础跳数 × 情景 `slip_mult`。
        """
        defaults = self.cfg.default
        base = {
            "entry": defaults.slip_entry_ticks,
            "exit": defaults.slip_exit_ticks,
            "stop": defaults.slip_stop_ticks,
        }
        if kind not in base:
            raise ValueError(f"未知滑点类型 {kind!r}，只允许 {sorted(base)}")
        extra = defaults.slip_session_open_extra if (kind == "entry" and session_open) else 0
        return (float(base[kind]) + float(extra)) * float(ticks) * self.slip_mult

    def fill_price(
        self,
        order_price: float,
        direction: int,
        kind: str,
        tick: float,
        *,
        session_open: bool = False,
    ) -> float:
        """成交价 = 委托基准价 + 方向 × 滑点（设计 §7.1：开仓 `O + dir × slip`，平仓与止损反向）。"""
        slip = self.slip_ticks(kind, session_open=session_open, ticks=float(tick))
        sign = 1.0 if kind == "entry" else -1.0
        return float(order_price) + float(direction) * sign * slip

    # -- 手续费 ---------------------------------------------------------------
    def _product(self, product: str) -> CostProductCfg | None:
        """品种覆盖节（可选）；未列出的品种按 [broker] 规则（设计 §7.2）。"""
        return self.cfg.products.get(product)

    def _quote_value(self, symbol: str, *keys: str) -> float | None:
        item = self.contracts.get(symbol) or {}
        for key in keys:
            value = item.get(key)
            if value is None:
                continue
            try:
                number = float(value)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                continue
            if not _is_nan(number):
                return number
        return None

    def _exchange_rate(self, symbol: str) -> float | None:
        """交易所标准比率 = 每手手续费 / (前结算价 × 乘数)（设计 §7.2）。

        历史合约（快照中 `commission` / `pre_settlement` 为空的已退市合约）按设计 §7.2
        回退到该品种当前主力合约的反算比率。
        """
        commission = self._quote_value(symbol, "commission")
        settlement = self._quote_value(symbol, "pre_settlement")
        multiple = self._quote_value(symbol, "volume_multiple")
        if commission is None or not settlement or not multiple:
            main = self._current_symbol(symbol)
            if not main:
                return None
            if commission is None:
                commission = self._quote_value(main, "commission")
            if not settlement:
                settlement = self._quote_value(main, "pre_settlement")
            if not multiple:
                multiple = self._quote_value(main, "volume_multiple")
        if commission is None or not settlement or not multiple:
            return None
        return float(commission) / (float(settlement) * float(multiple))

    def _override_fee(self, product: str, offset: str) -> float | None:
        cfg = self._product(product)
        if cfg is None:
            return None
        field = {"OPEN": "open_fee", "CLOSE": "close_fee", "CLOSETODAY": "close_today_fee"}[offset]
        value = float(getattr(cfg, field))
        return None if _is_nan(value) else value

    def commission(
        self,
        product: str,
        price: float,
        multiplier: float,
        offset: str,
        *,
        symbol: str = "",
        is_close_today: bool = False,
    ) -> CostBreakdown:
        """单笔手续费（设计 §7.2 确定规则）。

        - 单边 = `max(交易所标准比率, fee_ratio) × 成交价 × 乘数 × fee_markup × fee_mult`；
        - 平今单边 = `close_today_mult ×` 开仓单边（平今判定按交易日，由调用方传入 `is_close_today`）；
        - 品种覆盖节中非 nan 的值（元/手）优先于 `[broker]` 规则。
        """
        resolved = "CLOSETODAY" if (offset == "CLOSE" and is_close_today) else offset
        if resolved not in {"OPEN", "CLOSE", "CLOSETODAY"}:
            raise ValueError(f"未知手续费方向 {offset!r}")
        markup = float(self.cfg.default.fee_markup) * self.fee_mult
        override = self._override_fee(product, resolved)
        if override is not None:
            return CostBreakdown(price=float(price), commission=float(override * markup), fee_source=SOURCE_CONFIG)
        rate = self._exchange_rate(symbol)
        fee_ratio = float(self.cfg.broker.fee_ratio)
        if rate is None:
            quote_fee = self._quote_value(symbol, "commission")
            if quote_fee is not None and float(price) > 0 and float(multiplier) > 0:
                rate = float(quote_fee) / (float(price) * float(multiplier))
                source = SOURCE_QUOTE_COMMISSION
            else:
                rate = fee_ratio
                source = SOURCE_BROKER_NO_EXCHANGE
        else:
            source = SOURCE_BROKER
            if self.cfg.broker.fee_floor == "exchange":
                rate = max(float(rate), fee_ratio)
            else:
                rate = fee_ratio
        if resolved == "CLOSETODAY":
            rate = float(rate) * float(self.cfg.broker.close_today_mult)
        self._fee_source = source
        amount = float(rate) * float(price) * float(multiplier) * markup
        return CostBreakdown(price=float(price), commission=float(amount), fee_source=source)

    def roundtrip_fee(self, product: str, price: float, multiplier: float, *, symbol: str = "") -> float:
        """`roundtrip_fee = open_fee + max(close_fee, close_today_fee)`（设计 §7.2 第 3 条，取最坏）。"""
        open_fee = self.commission(product, price, multiplier, "OPEN", symbol=symbol).commission
        close_fee = self.commission(product, price, multiplier, "CLOSE", symbol=symbol).commission
        close_today = self.commission(
            product, price, multiplier, "CLOSE", symbol=symbol, is_close_today=True
        ).commission
        return float(open_fee + max(close_fee, close_today))

    # -- 保证金 ---------------------------------------------------------------
    def margin_rate(
        self,
        product: str,
        *,
        symbol: str = "",
        pre_settlement: float | None = None,
        multiplier: float | None = None,
    ) -> float:
        """保证金率（设计 §7.2、`02-risk.md` §4.3）。

        `broker_margin_rate = margin / (pre_settlement × 乘数) + margin_add + margin_add_stress`；
        品种覆盖节中非 nan 的 `broker_margin_rate` 优先于 `[broker]` 规则。
        """
        stress = float(self.cfg.scenarios[self.scenario].margin_add_stress)
        cfg = self._product(product)
        if cfg is not None:
            override = float(cfg.broker_margin_rate)
            if not _is_nan(override):
                return override + stress
        margin = self._quote_value(symbol, "margin")
        settlement = pre_settlement if pre_settlement is not None else self._quote_value(symbol, "pre_settlement")
        multiple = multiplier if multiplier is not None else self._quote_value(symbol, "volume_multiple")
        if margin is None:
            # 设计 §7.2：历史合约缺快照字段时回退到该品种当前上市合约的保证金。
            main = self._current_symbol(symbol)
            if main:
                margin = self._quote_value(main, "margin")
                if not settlement:
                    settlement = self._quote_value(main, "pre_settlement")
                if not multiple:
                    multiple = self._quote_value(main, "volume_multiple")
        if margin is None or not settlement or not multiple:
            raise ValueError(f"{product} 保证金率缺失且快照无法反算（symbol={symbol!r}）")
        self._margin_source = SOURCE_BROKER
        base = float(margin) / (float(settlement) * float(multiple)) + float(self.cfg.broker.margin_add)
        return base + stress


def penalty_trades(trades: int) -> float:
    """目标函数的交易笔数惩罚（设计 §7.2）：单策略全池样本内 < 100 笔时罚 0.5。"""
    return 0.5 if int(trades) < 100 else 0.0


def objective(calmar: float, sensitivity: float, trades: int) -> float:
    """样本内参数选择目标函数（设计 §7.2）。

    `objective = Calmar_IS × (1 − sensitivity) − penalty_trades`；`Calmar_IS ≤ 0` 时直接取 `Calmar_IS`。
    """
    if calmar != calmar or calmar <= 0:
        return float(calmar)
    return float(calmar) * (1.0 - float(sensitivity)) - penalty_trades(trades)

