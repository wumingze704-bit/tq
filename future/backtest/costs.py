"""手续费、滑点与惩罚项（设计 §7.2）。

三种情景（基准 / 压力 / 极端）只改变滑点倍数与手续费倍数；每个品种的手续费口径（`per_lot` / `ratio`）、
平今判定（按交易日，不按自然日）、`roundtrip_fee` 取最坏，以及费率缺失时回退到快照 `contracts.json` 的
`commission` / `margin` 并标注来源，都在本模块内完成。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from cta.config import CostProductCfg, CostsConfig

#: 情景名（设计 §7.2 表格）。
SCENARIOS: tuple[str, ...] = ("base", "stress", "extreme")

#: 手续费与保证金率的来源标注（写入 run 的 meta.json）。
SOURCE_CONFIG = "config"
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
    def _product(self, product: str) -> CostProductCfg:
        try:
            return self.cfg.products[product]
        except KeyError as exc:
            raise ValueError(f"成本配置缺少品种 {product!r}") from exc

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

    def _fee_rate(self, product: str, offset: str) -> tuple[float, str, str]:
        """返回 (费率, fee_type, 来源)；offset 为 OPEN / CLOSE / CLOSETODAY。"""
        cfg = self._product(product)
        field = {"OPEN": "open_fee", "CLOSE": "close_fee", "CLOSETODAY": "close_today_fee"}[offset]
        value = float(getattr(cfg, field))
        if not _is_nan(value):
            return value, cfg.fee_type, SOURCE_CONFIG
        return float("nan"), cfg.fee_type, SOURCE_QUOTE_COMMISSION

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
        """单笔手续费（设计 §7.2 计费口径）。

        - `offset`：OPEN / CLOSE / CLOSETODAY；`is_close_today=True` 时改用 `close_today_fee`
          （平今判定按交易日，由调用方按 `exit.trading_day == entry.trading_day` 传入）。
        - `per_lot` 按元/手；`ratio` = 费率 × 真实成交价 × 乘数；结果再 × `fee_markup` × 情景 `fee_mult`。
        - 配置为 nan 时用快照 `commission` 作为默认值，并把 `fee_source` 标为 `quote_commission`。
        """
        resolved = "CLOSETODAY" if (offset == "CLOSE" and is_close_today) else offset
        if resolved not in {"OPEN", "CLOSE", "CLOSETODAY"}:
            raise ValueError(f"未知手续费方向 {offset!r}")
        if resolved == "CLOSETODAY" and _is_nan(float(self._product(product).close_today_fee)):
            # 平今费率缺失：按平昨费率计，取最坏由 roundtrip_fee 负责
            resolved = "CLOSE"
        rate, fee_type, source = self._fee_rate(product, resolved)
        if _is_nan(rate):
            quote_fee = self._quote_value(symbol, "commission")
            if quote_fee is None:
                raise ValueError(f"{product} 手续费既未配置也无快照 commission（symbol={symbol!r}）")
            rate = quote_fee
            fee_type = "per_lot"
            source = SOURCE_QUOTE_COMMISSION
            self._fee_source = SOURCE_QUOTE_COMMISSION
        markup = float(self.cfg.default.fee_markup) * self.fee_mult
        if fee_type == "per_lot":
            amount = rate * markup
        elif fee_type == "ratio":
            amount = rate * float(price) * float(multiplier) * markup
        else:  # pragma: no cover - 配置校验已限制取值
            raise ValueError(f"{product} 的 fee_type 非法：{fee_type!r}")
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

        取配置 `broker_margin_rate` × `margin_markup`；缺失（nan）时用快照
        `margin / (pre_settlement × 乘数)` 反算，并把 `margin_source` 标为 `quote_margin`。
        """
        cfg = self._product(product)
        rate = float(cfg.broker_margin_rate)
        if not _is_nan(rate):
            return rate * float(self.cfg.default.margin_markup)
        margin = self._quote_value(symbol, "margin")
        if margin is None:
            raise ValueError(f"{product} 保证金率缺失且快照无 margin（symbol={symbol!r}）")
        settlement = pre_settlement if pre_settlement is not None else self._quote_value(symbol, "pre_settlement")
        multiple = multiplier if multiplier is not None else self._quote_value(symbol, "volume_multiple")
        if not settlement or not multiple:
            raise ValueError(f"{product} 无法由快照反算保证金率（symbol={symbol!r}）")
        self._margin_source = SOURCE_QUOTE_MARGIN
        return float(margin) / (float(settlement) * float(multiple)) * float(self.cfg.default.margin_markup)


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

