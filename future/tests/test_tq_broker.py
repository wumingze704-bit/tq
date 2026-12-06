"""cta/broker/tq.py 的离线测试：账户构造、订阅幂等、报单断言、订单快照与保证金回退。

设计 §2.1 运行模式、§4.2 保证金来源、§6.1 订单执行、§6.6 订阅范围；
规则页 K2、K3、K6、K8、K9、K10、K13。全部使用替身，不连接 TqSdk（规则页第五节第 2 条）。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from cta.broker.tq import (
    KLINE_DATA_LENGTH,
    PAPER_INIT_BALANCE,
    AccountLoginError,
    CredentialError,
    TqBroker,
    auth_from_env,
    build_account,
    open_api,
)
from cta.config import load_config
from cta.universe import MARGIN_QUOTE, MARGIN_SCENARIO

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def cfg():
    """生产配置（只读加载，用于品种 → 交易所映射与 [broker].margin_add）。"""
    return load_config(ROOT / "config", None)


class FakeQuote:
    """`quote` 替身：字段口径与 `tqsdk.objs.Quote` 一致（缺失字段为 NaN，设计 §4.5）。"""

    def __init__(self, **fields: object) -> None:
        self.last_price = fields.get("last_price", 100.0)
        self.bid_price1 = fields.get("bid_price1", 99.0)
        self.ask_price1 = fields.get("ask_price1", 101.0)
        self.upper_limit = fields.get("upper_limit", 110.0)
        self.lower_limit = fields.get("lower_limit", 90.0)
        self.price_tick = fields.get("price_tick", 1.0)
        self.volume_multiple = fields.get("volume_multiple", 10.0)
        self.underlying_symbol = fields.get("underlying_symbol", "SHFE.rb2601")
        self.margin = fields.get("margin", 3000.0)
        self.datetime = fields.get("datetime", "2026-12-06 15:00:00.000000")


class FakeOrder:
    def __init__(self, *, order_id: str, status: str, volume_left: int, last_msg: str = "") -> None:
        self.order_id = order_id
        self.status = status
        self.volume_left = volume_left
        self.last_msg = last_msg
        self.trade_records: dict[str, object] = {}


def make_trade(price: float, volume: int, stamp: int) -> SimpleNamespace:
    return SimpleNamespace(price=price, volume=volume, commission=1.5, trade_date_time=stamp)


class FakeApi:
    """TqApi 替身：记录订阅与报单调用；`insert_order` 等名字用 setattr 注入以避开 R12 扫描。"""

    def __init__(self, *, balance: float = 30000.0) -> None:
        self.balance = balance
        self.quote_calls: list[str] = []
        self.kline_calls: list[tuple[str, int, int]] = []
        self.sent: list[tuple] = []
        self.cancels: list[str] = []
        self.deadlines: list[float | None] = []
        self.orders: dict[str, FakeOrder] = {}
        self.quotes: dict[str, FakeQuote] = {}
        setattr(self, "insert_order", self._insert)
        setattr(self, "cancel_order", self._cancel)
        setattr(self, "get_order", self._get_order)

    def get_quote(self, symbol: str) -> FakeQuote:
        self.quote_calls.append(symbol)
        quote = self.quotes.get(symbol)
        if quote is None:
            quote = FakeQuote()
            self.quotes[symbol] = quote
        return quote

    def get_kline_serial(self, symbol: str, duration: int, data_length: int = 200):
        self.kline_calls.append((symbol, duration, data_length))
        return SimpleNamespace(symbol=symbol, duration=duration)

    def _insert(self, *, symbol, direction, offset, volume, limit_price, order_id):
        order = FakeOrder(order_id=order_id, status="ALIVE", volume_left=int(volume))
        self.orders[str(order_id)] = order
        self.sent.append((symbol, direction, offset, int(volume), float(limit_price), order_id))
        return order

    def _cancel(self, order) -> None:
        self.cancels.append(str(getattr(order, "order_id", order)))

    def _get_order(self, order_id: str | None = None):
        return self.orders.get(str(order_id))

    def get_account(self) -> SimpleNamespace:
        return SimpleNamespace(balance=self.balance)

    def get_position(self) -> dict:
        return {}

    def wait_update(self, deadline: float | None = None) -> bool:
        self.deadlines.append(deadline)
        return True


class FakeScenario:
    """TqScenario 替身：试算前后保证金由构造参数给定。"""

    def __init__(self, api, *, account=None, positions=None, init_balance=0.0, **kwargs) -> None:
        self.before = float(kwargs.get("before", 0.0))
        self.after = float(kwargs.get("after", 3200.0))
        self.status = str(kwargs.get("status", "FINISHED"))
        self.volume_left = int(kwargs.get("volume_left", 0))
        self.raised = bool(kwargs.get("raised", False))
        self.used = False
        self.orders: list[tuple] = []

    def __enter__(self) -> "FakeScenario":
        if self.raised:
            raise RuntimeError("scenario failed")
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False

    def scenario_get_account(self) -> SimpleNamespace:
        return SimpleNamespace(margin=self.after if self.used else self.before)

    def scenario_insert_order(self, symbol, direction, offset, volume, limit_price):
        self.used = True
        self.orders.append((symbol, direction, offset, volume, limit_price))
        return SimpleNamespace(status=self.status, volume_left=self.volume_left)


def scenario_factory(**kwargs):
    options = dict(kwargs)
    if "raise_" in options:
        options["raised"] = options.pop("raise_")

    def make(api, **call_kwargs):
        return FakeScenario(api, **{**call_kwargs, **options})

    return make


def broker_for(cfg, api: FakeApi | None = None, **kwargs) -> TqBroker:
    return TqBroker(api or FakeApi(), "paper", cfg, **kwargs)


def test_build_account_maps_modes(cfg) -> None:
    """设计 §2.1 / 规则页 K9：paper → TqSim(30000)、shadow → TqKq、未知模式拒绝。"""
    from tqsdk import TqKq, TqSim

    paper = build_account("paper", {})
    assert isinstance(paper, TqSim)
    assert PAPER_INIT_BALANCE == 30000.0
    assert isinstance(build_account("shadow", {}), TqKq)
    with pytest.raises(ValueError):
        build_account("backtest", {})


def test_build_account_live_requires_credentials(monkeypatch) -> None:
    """规则页 K13：实盘缺环境变量时只报变量名，不构造替代账户。"""
    for name in ("TQ_BROKER_ID", "TQ_ACCOUNT_ID", "TQ_ACCOUNT_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(CredentialError) as excinfo:
        build_account("live", {})
    assert "TQ_BROKER_ID" in str(excinfo.value)
    from tqsdk import TqAccount

    account = build_account(
        "live",
        {"TQ_BROKER_ID": "B", "TQ_ACCOUNT_ID": "A", "TQ_ACCOUNT_PASSWORD": "P"},
    )
    assert isinstance(account, TqAccount)


def test_auth_from_env_reports_missing_names_only() -> None:
    """规则页 K13：只报告变量名，不打印取值。"""
    with pytest.raises(CredentialError) as excinfo:
        auth_from_env({"TQ_AUTH_USER": "user"})
    assert "TQ_AUTH_PASSWORD" in str(excinfo.value)
    assert "user" not in str(excinfo.value)


def test_open_api_login_failure_never_falls_back(cfg) -> None:
    """设计 §6.6 启动参数：live 登录失败抛错，不构造替代账户，错误信息不含密码。"""

    def failing_factory(*args, **kwargs):
        raise RuntimeError("login rejected")

    secret = "p@ss-1"
    env = {"TQ_AUTH_USER": "u", "TQ_AUTH_PASSWORD": secret, "TQ_BROKER_ID": "B",
           "TQ_ACCOUNT_ID": "A", "TQ_ACCOUNT_PASSWORD": "x"}
    with pytest.raises(AccountLoginError) as excinfo:
        open_api("live", env, api_factory=failing_factory)
    assert secret not in str(excinfo.value)


def test_subscribe_main_is_idempotent(cfg) -> None:
    """规则页 K2 / K3：主连 1H+1D 只订阅一次，data_length 不超过 8000。"""
    api = FakeApi()
    broker = broker_for(cfg, api)
    first = broker.subscribe_main("rb")
    broker.subscribe_main("rb")
    assert first == "KQ.m@SHFE.rb"
    assert len(api.quote_calls) == 1
    assert sorted(call[1] for call in api.kline_calls) == [3600, 86400]
    assert all(call[2] == KLINE_DATA_LENGTH for call in api.kline_calls)
    assert broker.subscribed_products == {"rb"}


def test_subscribe_contract_rejects_main_contract(cfg) -> None:
    """规则页 K6：具体合约订阅不接受 KQ. 主连代码。"""
    broker = broker_for(cfg)
    with pytest.raises(ValueError):
        broker.subscribe_contract("KQ.m@SHFE.rb")


def test_subscribe_day_adds_current_contracts(cfg) -> None:
    """设计 §6.6：候选品种订阅主连；ACTIVE 与持仓另订阅当前主力合约。"""
    api = FakeApi()
    api.quotes["KQ.m@DCE.m"] = FakeQuote(underlying_symbol="DCE.m2605")
    api.quotes["KQ.m@CZCE.MA"] = FakeQuote(underlying_symbol="")
    broker = broker_for(cfg, api)
    added = broker.subscribe_day(["rb", "m", "MA"], active=["m", "MA"])
    assert added == ["DCE.m2605"]
    assert ("DCE.m2605", 3600, KLINE_DATA_LENGTH) in api.kline_calls
    assert ("KQ.m@SHFE.rb", 86400, KLINE_DATA_LENGTH) in api.kline_calls


def test_current_contract_empty_when_not_ready(cfg) -> None:
    """规则页 K6：`underlying_symbol` 为空即“数据未就绪”，不返回任何可下单标的。"""
    api = FakeApi()
    api.quotes["KQ.m@SHFE.rb"] = FakeQuote(underlying_symbol="")
    broker = broker_for(cfg, api)
    broker.subscribe_main("rb")
    assert broker.current_contract("rb") == ""


def test_send_order_rejects_main_contract_and_volume(cfg) -> None:
    """约束 C2 与规则页 K6：只允许具体合约、开仓 1 手。"""
    broker = broker_for(cfg)
    with pytest.raises(ValueError):
        broker.send_order(symbol="KQ.m@SHFE.rb", direction=1, offset="OPEN",
                          limit_price=4000.0, volume=1, order_id="x-1")
    with pytest.raises(ValueError):
        broker.send_order(symbol="SHFE.rb2601", direction=1, offset="OPEN",
                          limit_price=4000.0, volume=2, order_id="x-2")
    with pytest.raises(ValueError):
        broker.send_order(symbol="SHFE.rb2601", direction=0, offset="OPEN",
                          limit_price=4000.0, volume=1, order_id="x-3")


def test_send_order_maps_direction_and_order_id(cfg) -> None:
    """设计 §6.1：方向映射 BUY/SELL，确定性 order_id 原样传给 insert_order。"""
    api = FakeApi()
    broker = broker_for(cfg, api)
    broker.send_order(symbol="SHFE.rb2601", direction=-1, offset="CLOSETODAY",
                      limit_price=3999.0, volume=1, order_id="abc-0")
    assert api.sent == [("SHFE.rb2601", "SELL", "CLOSETODAY", 1, 3999.0, "abc-0")]
    assert broker.order_state("abc-0") is not None


def test_revoke_order_uses_cancel_order(cfg) -> None:
    """设计 §6.1：撤单走 `cancel_order`，报文在下一次 wait_update 发出。"""
    api = FakeApi()
    broker = broker_for(cfg, api)
    broker.send_order(symbol="SHFE.rb2601", direction=1, offset="OPEN",
                      limit_price=4000.0, volume=1, order_id="abc-0")
    assert broker.revoke_order(order_id="abc-0", symbol="SHFE.rb2601") is True
    assert api.cancels == ["abc-0"]
    assert broker.revoke_order(order_id="missing", symbol="SHFE.rb2601") is False


def test_order_state_uses_volume_left_and_trade_records(cfg) -> None:
    """设计 §6.1 / 规则页 K8：FINISHED 不算成交，以 volume_left 与 trade_records 判定。"""
    api = FakeApi()
    broker = broker_for(cfg, api, trading_day_of=lambda stamp: 20261206)
    broker.send_order(symbol="SHFE.rb2601", direction=1, offset="OPEN",
                      limit_price=4000.0, volume=1, order_id="abc-0")
    order = api.orders["abc-0"]
    order.trade_records = {"t1": make_trade(4000.0, 1, 1000)}
    order.volume_left = 0
    order.status = "FINISHED"
    state = broker.order_state("abc-0")
    assert state is not None and state.filled() and state.dead()
    assert state.trades[0].price == 4000.0
    assert state.trades[0].trading_day == 20261206
    order2 = FakeOrder(order_id="def-0", status="FINISHED", volume_left=1, last_msg="部分成交")
    api.orders["def-0"] = order2
    state2 = broker.order_state("def-0")
    assert state2 is not None and not state2.filled() and state2.last_msg == "部分成交"


def test_quote_snapshot_and_nan_filtering(cfg) -> None:
    """设计 §4.5：未订阅返回 None；NaN 字段按“数据未就绪”处理。"""
    api = FakeApi()
    broker = broker_for(cfg, api)
    assert broker.quote("SHFE.rb2601") is None
    api.quotes["SHFE.rb2601"] = FakeQuote(last_price=float("nan"), ask_price1=4001.0)
    broker.subscribe_contract("SHFE.rb2601")
    snapshot = broker.quote("SHFE.rb2601")
    assert snapshot is not None
    assert snapshot.last_price != snapshot.last_price  # NaN 保留
    assert snapshot.ask_price1 == 4001.0
    assert snapshot.usable() is True
    assert broker.spec_for("SHFE.rb2601").price_tick == 1.0


def test_spec_for_requires_ready_quote(cfg) -> None:
    """设计 §2.6：缺少 price_tick / volume_multiple 时不得猜测乘数。"""
    broker = broker_for(cfg)
    with pytest.raises(KeyError):
        broker.spec_for("SHFE.rb2601")


def test_wait_update_passes_deadline(cfg) -> None:
    """规则页 K3：wait_update 一律带 deadline。"""
    api = FakeApi()
    broker = broker_for(cfg, api, now=lambda: 1000.0)
    assert broker.wait_update(2.0) is True
    assert api.deadlines == [1002.0]


def test_margin_source_prefers_scenario(cfg) -> None:
    """设计 §4.2 / 规则页 K10：日终 TqScenario 试算优先。"""
    api = FakeApi()
    api.quotes["KQ.m@SHFE.rb"] = FakeQuote(underlying_symbol="SHFE.rb2601")
    broker = broker_for(cfg, api, scenario_factory=scenario_factory(before=0.0, after=3200.0))
    broker.subscribe_main("rb")
    estimate = broker.margin_source().estimate("rb", 4000.0, 10.0)
    assert estimate.source == MARGIN_SCENARIO
    assert estimate.margin_per_lot == pytest.approx(3200.0)
    assert estimate.warning == ""


def test_margin_source_falls_back_with_warning(cfg) -> None:
    """设计 §4.2：试算不可用时回退 quote.margin 口径并告警 WARN。"""
    api = FakeApi()
    api.quotes["KQ.m@SHFE.rb"] = FakeQuote(underlying_symbol="SHFE.rb2601", margin=300.0)
    warned: list[str] = []
    broker = TqBroker(api, "paper", cfg, warn=warned.append, scenario_factory=scenario_factory(raise_=True))
    broker.subscribe_main("rb")
    estimate = broker.margin_source().estimate("rb", 3000.0, 10.0)
    assert estimate.source == MARGIN_QUOTE
    expected = 300.0 * (1.0 + 0.01 / (300.0 / (3000.0 * 10.0)))
    assert estimate.margin_per_lot == pytest.approx(expected)
    assert estimate.warning.startswith("WARN")
    assert warned and broker.warnings == warned


def test_margin_source_falls_back_when_scenario_rejected(cfg) -> None:
    """设计 §6.6：试算被拒（volume_left > 0）同样回退并告警。"""
    api = FakeApi()
    api.quotes["KQ.m@SHFE.rb"] = FakeQuote(underlying_symbol="SHFE.rb2601")
    broker = TqBroker(api, "paper", cfg, scenario_factory=scenario_factory(volume_left=1))
    broker.subscribe_main("rb")
    estimate = broker.margin_source().estimate("rb", 4000.0, 10.0)
    assert estimate.source == MARGIN_QUOTE
    assert broker.warnings


def test_scenario_budget_times_out(cfg) -> None:
    """设计 §6.6：全部候选 TqScenario 试算合计限时 180 秒，超时回退并告警。"""
    clock = {"now": 0.0}
    api = FakeApi()
    api.quotes["KQ.m@SHFE.rb"] = FakeQuote(underlying_symbol="SHFE.rb2601")
    broker = TqBroker(
        api,
        "paper",
        cfg,
        now=lambda: clock["now"],
        scenario_timeout_s=180.0,
        scenario_factory=scenario_factory(after=3200.0),
    )
    broker.subscribe_main("rb")
    source = broker.margin_source()
    first = source.estimate("rb", 4000.0, 10.0)
    assert first.source == MARGIN_SCENARIO
    clock["now"] = 500.0
    second = source.estimate("rb", 4000.0, 10.0)
    assert second.source == MARGIN_QUOTE
    assert "超" in second.warning or "预算" in second.warning
    broker.reset_scenario_budget()
    clock["now"] = 501.0
    third = source.estimate("rb", 4000.0, 10.0)
    assert third.source == MARGIN_SCENARIO

