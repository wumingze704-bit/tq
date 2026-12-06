"""TqSdk 账户适配层：paper 用本地模拟、shadow 用快期模拟、live 用期货资金账户。

本模块是全工程唯一允许调用 `insert_order` / `cancel_order` 的位置（设计 §6.1、规则页 K8），
也是唯一构造 TqSim / TqKq / TqAccount 的位置（规则页 K9）。凭据只从环境变量读取与使用，
不写入任何文件、日志或报告（规则页 K13）。

设计：§2.1 运行模式、§2.6 核心数据结构、§4.2 保证金来源、§6.1 订单执行、§6.2 换月后补订阅、
§6.6 订阅范围与启动参数；规则页 K2（data_length ≤ 8000）、K3（只订阅一次）、K6（主连只能看）、
K10（TqScenario 只在日终试算）、K13、K15（报告真实）。
"""

from __future__ import annotations

import math
import os
import time
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta, timezone

from tqsdk import TqAccount, TqApi, TqAuth, TqKq, TqSim
from tqsdk.scenario import TqScenario

from cta.broker.base import ContractSpec
from cta.config import Config
from cta.data.roll import main_symbol
from cta.execution import OrderSnapshot, QuoteSnapshot, TradeRecord
from cta.universe import MarginSource, QuoteMarginSource, ScenarioMarginSource

#: 规则页 K2：`get_kline_serial` 的 data_length 上限（SDK 上限 10000，本项目取 8000）。
KLINE_DATA_LENGTH = 8000
#: 规则页 K9 + 约束 C1：paper 模式 `TqSim(init_balance=30000)`。
PAPER_INIT_BALANCE = 30000.0
#: 设计 §6.6：15:15 日终的 TqScenario 保证金试算，全部候选合计限时 180 秒。
SCENARIO_TIMEOUT_S = 180.0
#: 规则页 K2：只使用 1H 与日线（duration_seconds = 3600 / 86400）。
PERIOD_SECONDS = {"1h": 3600, "1d": 86400}
#: 设计 §6.6：启动时每个候选品种订阅主连 1H 与 1D。
MAIN_PERIODS: tuple[str, ...] = ("1h", "1d")
#: 允许的运行模式（设计 §2.1）。
MODES: tuple[str, ...] = ("paper", "shadow", "live")
#: 规则页 K13：凭据只从这些环境变量取（实盘三个变量只有 live 模式需要）。
AUTH_ENV = ("TQ_AUTH_USER", "TQ_AUTH_PASSWORD")
LIVE_ENV = ("TQ_BROKER_ID", "TQ_ACCOUNT_ID", "TQ_ACCOUNT_PASSWORD")

BEIJING = timezone(timedelta(hours=8))


class CredentialError(RuntimeError):
    """缺少必需的环境变量（只报告变量名，绝不打印取值，规则页 K13）。"""


class AccountLoginError(RuntimeError):
    """账户登录失败；live 模式绝不回退为模拟账户（规则页 K9）。"""


def _num(value: object) -> float | None:
    """把 SDK 的 float('nan') / None 统一成 `float | None`（设计 §4.5 数据未就绪口径）。"""
    if value is None:
        return None
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def auth_from_env(env: Mapping[str, str] | None = None) -> TqAuth:
    """构造 `TqAuth`（快期服务认证）；缺变量时抛 `CredentialError`（规则页 K13）。"""
    source = os.environ if env is None else env
    missing = [name for name in AUTH_ENV if not source.get(name)]
    if missing:
        raise CredentialError(f"缺少环境变量 {', '.join(missing)}（见规则页 K13，只能由使用者本人设置）")
    return TqAuth(str(source[AUTH_ENV[0]]), str(source[AUTH_ENV[1]]))


def build_account(mode: str, env: Mapping[str, str] | None = None) -> TqSim | TqKq | TqAccount:
    """按运行模式构造账户对象（设计 §2.1、规则页 K9）。

    - `paper`  → `TqSim(init_balance=30000)`（进程内本地模拟，重启即清空）；
    - `shadow` → `TqKq()`（快期模拟）；
    - `live`   → `TqAccount(...)`（期货资金账户；登录失败只报告，绝不回退为模拟）。
    """
    name = str(mode)
    if name not in MODES:
        raise ValueError(f"未知运行模式 {mode!r}，只允许 {list(MODES)}")
    if name == "paper":
        return TqSim(init_balance=PAPER_INIT_BALANCE)
    if name == "shadow":
        return TqKq()
    source = os.environ if env is None else env
    missing = [key for key in LIVE_ENV if not source.get(key)]
    if missing:
        raise CredentialError(f"实盘缺少环境变量 {', '.join(missing)}（见规则页 K13，只能由使用者本人设置）")
    return TqAccount(str(source[LIVE_ENV[0]]), str(source[LIVE_ENV[1]]), str(source[LIVE_ENV[2]]))


def open_api(
    mode: str,
    env: Mapping[str, str] | None = None,
    *,
    api_factory: Callable[..., TqApi] | None = None,
    **api_kwargs: object,
) -> tuple[TqApi, TqSim | TqKq | TqAccount]:
    """建立唯一一个 `TqApi` 会话（规则页 K16：单一会话、串行请求）。

    登录失败抛 `AccountLoginError`：`live` 模式绝不回退为模拟账户（设计 §6.6“启动参数”）。
    错误信息只含异常类型，不含账户号、密码或服务器地址（规则页 K13）。
    """
    auth = auth_from_env(env)
    account = build_account(mode, env)
    factory = api_factory or TqApi
    try:
        api = factory(account, auth=auth, **api_kwargs)
    except Exception as exc:  # noqa: BLE001 - 登录失败一律转成明确错误，不回退
        raise AccountLoginError(f"{mode} 模式登录失败（{type(exc).__name__}）；不构造替代账户") from exc
    return api, account



class TqBroker:
    """`Gateway` 与保证金来源的 TqSdk 实现（设计 §6.1、§6.6、§4.2）。

    - 行情与 K 线只订阅一次并保存引用，用 `wait_update` 推进（规则页 K3）；
    - 交易一律用 `quote.underlying_symbol` 解析出的具体合约，主连只能看（规则页 K6）；
    - 保证金优先用 `TqScenario` 账户专属试算（仅日终任务调用，合计限时 180 秒），
      失败或超时回退 `quote.margin` 口径并告警 WARN（设计 §4.2、§6.6、规则页 K10）。
    """

    def __init__(
        self,
        api: TqApi,
        mode: str,
        cfg: Config,
        *,
        account: TqSim | TqKq | TqAccount | None = None,
        trading_day_of: Callable[[int], int] | None = None,
        now: Callable[[], float] | None = None,
        warn: Callable[[str], None] | None = None,
        scenario_timeout_s: float = SCENARIO_TIMEOUT_S,
        scenario_factory: Callable[..., object] | None = None,
    ) -> None:
        self._api = api
        self._mode = str(mode)
        self._cfg = cfg
        self._account = account
        self._trading_day_of = trading_day_of
        self._now = now or time.time
        self._warn = warn
        self._scenario_timeout_s = float(scenario_timeout_s)
        self._scenario_factory = scenario_factory or TqScenario
        self._scenario_deadline: float | None = None
        self._quotes: dict[str, object] = {}
        self._klines: dict[tuple[str, str], object] = {}
        self._orders: dict[str, object] = {}
        self.subscribed_products: set[str] = set()
        self.warnings: list[str] = []

    # -- 订阅（设计 §6.6） ----------------------------------------------------
    def exchange_of(self, product: str) -> str:
        """品种所属交易所（`universe.toml [products.*].exchange`）。"""
        item = self._cfg.universe.products.get(product)
        if item is None:
            raise KeyError(f"未配置的品种 {product!r}")
        return str(item.exchange)

    def subscribe_main(self, product: str) -> str:
        """订阅主连 `KQ.m@<交易所>.<品种>` 的 1H 与 1D（规则页 K2、K3；只能看不能下单）。"""
        symbol = main_symbol(product, self.exchange_of(product))
        for period in MAIN_PERIODS:
            key = (symbol, period)
            if key not in self._klines:
                self._klines[key] = self._api.get_kline_serial(
                    symbol, PERIOD_SECONDS[period], data_length=KLINE_DATA_LENGTH
                )
        if symbol not in self._quotes:
            self._quotes[symbol] = self._api.get_quote(symbol)
        self.subscribed_products.add(product)
        return symbol

    def subscribe_contract(self, symbol: str) -> str:
        """订阅具体合约的 quote 与 1H（持仓、ACTIVE/WATCH 与换月后的新合约，设计 §6.2）。"""
        text = str(symbol)
        if text.upper().startswith("KQ."):
            raise ValueError(f"只能订阅具体合约：{text}（规则页 K6）")
        if text not in self._quotes:
            self._quotes[text] = self._api.get_quote(text)
        key = (text, "1h")
        if key not in self._klines:
            self._klines[key] = self._api.get_kline_serial(
                text, PERIOD_SECONDS["1h"], data_length=KLINE_DATA_LENGTH
            )
        return text

    def current_contract(self, product: str) -> str:
        """主连的 `underlying_symbol`；为空表示数据未就绪（规则页 K6）。"""
        symbol = main_symbol(product, self.exchange_of(product))
        quote = self._quotes.get(symbol)
        if quote is None:
            return ""
        underlying = getattr(quote, "underlying_symbol", "") or ""
        return str(underlying)

    def subscribe_day(
        self,
        products: Iterable[str],
        *,
        active: Iterable[str] = (),
        watch: Iterable[str] = (),
        holding: Iterable[str] = (),
    ) -> list[str]:
        """启动订阅：全部候选品种的主连 1H/1D（设计 §6.6 主机配置第 5 条）。

        `active`、`watch` 与 `holding` 另外订阅当前主力与持仓合约的 quote 与 1H；
        主力未就绪（`underlying_symbol` 为空）的品种先只订阅主连，15:15 日终任务再补齐。
        返回本次新订阅的具体合约（幂等：已订阅的不会重复订阅，规则页 K3）。
        """
        for product in products:
            self.subscribe_main(product)
        added: list[str] = []
        for product in list(dict.fromkeys([*active, *watch, *holding])):
            contract = self.current_contract(product)
            if not contract:
                continue
            self.subscribe_contract(contract)
            added.append(contract)
        return added

    # -- Gateway（设计 §6.1） -------------------------------------------------
    def quote(self, symbol: str) -> QuoteSnapshot | None:
        """当前行情快照；未订阅或数据未就绪返回 None（规则页 K3：不在循环里补订阅）。"""
        raw = self._quotes.get(str(symbol))
        if raw is None:
            return None
        return QuoteSnapshot(
            symbol=str(symbol),
            last_price=_num(getattr(raw, "last_price", None)) or math.nan,
            bid_price1=_num(getattr(raw, "bid_price1", None)),
            ask_price1=_num(getattr(raw, "ask_price1", None)),
            upper_limit=_num(getattr(raw, "upper_limit", None)),
            lower_limit=_num(getattr(raw, "lower_limit", None)),
            price_tick=_num(getattr(raw, "price_tick", None)),
        )

    def spec_for(self, symbol: str) -> ContractSpec:
        """具体合约的价格跳与乘数（来自 `quote.price_tick` / `quote.volume_multiple`）。"""
        raw = self._quotes.get(str(symbol))
        tick = _num(getattr(raw, "price_tick", None)) if raw is not None else None
        multiple = _num(getattr(raw, "volume_multiple", None)) if raw is not None else None
        if tick is None or multiple is None or tick <= 0 or multiple <= 0:
            raise KeyError(f"缺少合约 {symbol!r} 的 price_tick / volume_multiple（数据未就绪）")
        return ContractSpec(symbol=str(symbol), price_tick=float(tick), multiplier=float(multiple))

    # -- 下单与撤单（唯一位置，规则页 K8、K13） -------------------------------
    def send_order(
        self,
        *,
        symbol: str,
        direction: int,
        offset: str,
        limit_price: float,
        volume: int,
        order_id: str,
    ) -> str:
        """提交一笔委托（`Executor` 的 `Gateway.send_order` 实现）。

        报单前断言：标的是具体合约（非 `KQ.`，规则页 K6）、`volume == 1`（约束 C2）、方向 ±1；
        `order_id` 由 `Executor` 按确定性规则生成（设计 §6.1），报文在下一次 `wait_update()` 才发出。
        """
        text = str(symbol)
        if text.upper().startswith("KQ."):
            raise ValueError(f"禁止对主连下单：{text}（规则页 K6）")
        if int(volume) != 1:
            raise ValueError(f"volume 只能为 1（约束 C2），实际 {volume}")
        if int(direction) not in (1, -1):
            raise ValueError(f"direction 只能是 +1 / -1，实际 {direction}")
        side = "BUY" if int(direction) > 0 else "SELL"
        order = self._api.insert_order(
            symbol=text,
            direction=side,
            offset=str(offset),
            volume=1,
            limit_price=float(limit_price),
            order_id=str(order_id),
        )
        self._orders[str(order_id)] = order
        return str(order_id)

    def revoke_order(self, *, order_id: str, symbol: str) -> bool:
        """撤单；撤单报文同样在下一次 `wait_update()` 发出（规则页 K8）。"""
        order = self._orders.get(str(order_id))
        if order is None:
            order = self.fetch_order(str(order_id))
        if order is None:
            return False
        self._api.cancel_order(order)
        return True

    def fetch_order(self, order_id: str):
        """按确定性 `order_id` 查询柜台订单（重启后接管，设计 §6.1 幂等）。"""
        try:
            order = self._api.get_order(order_id=str(order_id))
        except Exception:  # noqa: BLE001 - 查询失败视为未知，由调用方决定是否重报
            return None
        if order is None:
            return None
        self._orders[str(order_id)] = order
        return order

    def order_state(self, order_id: str) -> OrderSnapshot | None:
        """订单快照：成交以 `volume_left` 与 `trade_records` 判定（设计 §6.1、规则页 K8）。"""
        order = self._orders.get(str(order_id))
        if order is None:
            order = self.fetch_order(str(order_id))
        if order is None:
            return None
        return OrderSnapshot(
            order_id=str(order_id),
            status=str(getattr(order, "status", "") or ""),
            volume_left=int(_num(getattr(order, "volume_left", None)) or 0),
            trades=self._trades_of(order),
            last_msg=str(getattr(order, "last_msg", "") or ""),
        )

    def _trades_of(self, order: object) -> tuple[TradeRecord, ...]:
        """`order.trade_records`（按 trade_id 的字典）→ `TradeRecord` 元组。"""
        records = getattr(order, "trade_records", None) or {}
        rows = records.values() if isinstance(records, Mapping) else records
        result: list[TradeRecord] = []
        for trade in rows:
            stamp = int(_num(getattr(trade, "trade_date_time", None)) or 0)
            result.append(
                TradeRecord(
                    price=float(_num(getattr(trade, "price", None)) or 0.0),
                    volume=int(_num(getattr(trade, "volume", None)) or 0),
                    commission=float(_num(getattr(trade, "commission", None)) or 0.0),
                    trade_time=stamp,
                    trading_day=self._trading_day(stamp),
                )
            )
        return tuple(result)

    def _trading_day(self, stamp_ns: int) -> int:
        """成交时间 → 交易日（`Fill.trading_day`，供平今平昨与流水）。

        调用方应注入 `trading_day_of`（`BarClock.trading_day_of`，夜盘归属下一交易日）；
        未注入时按北京时间自然日近似，仅用于本地演示。
        """
        if int(stamp_ns) <= 0:
            return 0
        if self._trading_day_of is not None:
            return int(self._trading_day_of(int(stamp_ns)))
        moment = datetime.fromtimestamp(int(stamp_ns) / 1e9, tz=BEIJING)
        return int(moment.strftime("%Y%m%d"))

    def wait_update(self, timeout_s: float = 1.0) -> bool:
        """推进一次更新，一律带 `deadline`（规则页 K3、K8）。"""
        return bool(self._api.wait_update(deadline=self._now() + float(timeout_s)))

    # -- 保证金（设计 §4.2、§6.6，规则页 K10） --------------------------------
    def reset_scenario_budget(self) -> None:
        """日终任务开始时重置 TqScenario 试算的 180 秒总预算（设计 §6.6）。"""
        self._scenario_deadline = None

    def quote_margin(self, product: str) -> float | None:
        """当前主力 `quote.margin`（每手保证金金额，不是比率，规则页 K10）。"""
        symbol = main_symbol(product, self.exchange_of(product))
        raw = self._quotes.get(symbol)
        if raw is None:
            return None
        return _num(getattr(raw, "margin", None))

    def scenario_margin(self, product: str, price: float) -> float | None:
        """用 `TqScenario` 试算单手开仓保证金（只在日终任务调用，规则页 K10）。

        返回试算出的每手保证金增量；数据未就绪、试算被拒或超出 180 秒总预算时返回 None
        （超预算抛 `TimeoutError`），由 `ScenarioMarginSource` 回退到 `quote.margin` 并告警 WARN。
        """
        contract = self.current_contract(product)
        if not contract:
            return None
        now = float(self._now())
        if self._scenario_deadline is None:
            self._scenario_deadline = now + self._scenario_timeout_s
        if now > self._scenario_deadline:
            raise TimeoutError(f"TqScenario 试算超过 {self._scenario_timeout_s:.0f} 秒总预算")
        funds = self._api.get_account()
        balance = _num(getattr(funds, "balance", None))
        if balance is None or balance <= 0.0:
            return None
        with self._scenario_factory(
            self._api,
            account=self._account,
            positions=self._api.get_position(),
            init_balance=float(balance),
        ) as trial:
            before = float(_num(trial.scenario_get_account().margin) or 0.0)
            order = trial.scenario_insert_order(contract, "BUY", "OPEN", 1, float(price))
            if str(getattr(order, "status", "")) != "FINISHED":
                return None
            if int(_num(getattr(order, "volume_left", None)) or 0) != 0:
                return None
            after = float(_num(trial.scenario_get_account().margin) or 0.0)
        margin = after - before
        if not math.isfinite(margin) or margin <= 0.0:
            return None
        return margin

    def margin_source(self) -> MarginSource:
        """保证金来源：TqScenario 试算 → `quote.margin` 回退（设计 §4.2）。"""
        fallback = QuoteMarginSource(
            self.quote_margin,
            margin_add=float(self._cfg.costs.broker.margin_add),
        )
        return ScenarioMarginSource(self.scenario_margin, fallback, self._warn_once)

    def _warn_once(self, message: str) -> None:
        """WARN 只登记一次并转交告警通道（设计 §6.4；不含凭据，规则页 K13）。"""
        text = str(message)
        if text in self.warnings:
            return
        self.warnings.append(text)
        if self._warn is not None:
            self._warn(text)

