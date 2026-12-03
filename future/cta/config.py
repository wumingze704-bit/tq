"""配置加载与校验（第二代）：读取 config/*.toml（冻结副本 + overlay），校验键名、类型与不可变约束。

设计 §2.5 配置结构、§1.6 运行时配置叠加与冻结清单、§4.4 参考权益与资金档位、
§7.2 徽商期货成本结构（[broker] 规则）。规则页第四节不可变约束 C2–C7 在加载时强制校验，
越界即抛 ConfigError 并写明约束编号。
"""

from __future__ import annotations

import hashlib
import math
import tomllib
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Mapping

#: 设计 §1.6 冻结清单（以 future/ 为根）。verify_progress V15 与 4-策略研究冻结时都引用本常量。
FROZEN_FILES: tuple[str, ...] = (
    "config/settings.toml",
    "config/universe.toml",
    "config/strategies.toml",
    "config/costs.toml",
    "CANDIDATE.json",
    "cta/config.py",
    "cta/models.py",
    "cta/clock.py",
    "cta/indicators.py",
    "cta/regime.py",
    "cta/universe.py",
    "cta/risk.py",
    "cta/stops.py",
    "cta/guard.py",
    "cta/fuse.py",
    "cta/portfolio.py",
    "cta/strategies/base.py",
    "cta/strategies/a_breakout.py",
    "cta/strategies/b_pullback.py",
    "cta/strategies/c_squeeze.py",
    "cta/strategies/d_meanrev.py",
    "cta/strategies/e_xsmom.py",
    "cta/strategies/g_ma_ladder.py",
    "cta/strategies/i_carry.py",
    "cta/strategies/k_keltner_fade.py",
    "cta/data/roll.py",
    "cta/data/bars.py",
    "cta/data/term.py",
)

#: 设计 §5.11 尺度，按保守程度排序（索引越小越保守）。
SCALES: tuple[str, ...] = ("conservative", "normal", "aggressive")
SCALE_RANK: Mapping[str, int] = MappingProxyType({name: i for i, name in enumerate(SCALES)})
#: 设计 §2.5：八个策略。
STRATEGY_NAMES: tuple[str, ...] = ("A", "B", "C", "D", "E", "G", "I", "K")
TERM_FILTERS: tuple[str, ...] = ("off", "veto", "damp")
REGIME_MODES: tuple[str, ...] = ("same", "not_against", "off")
PULLBACK_REFS: tuple[str, ...] = ("ema20", "ema20_or_boll")
K_ENVS: tuple[str, ...] = ("flat", "flat_or_with_trend")
#: 规则页 C7：只允许 1H 与 H4 信号周期。
SIGNAL_PERIODS: tuple[str, ...] = ("1h", "h4")
#: 规则页 C5：风险标尺周期只允许 1h 与 h4。
RISK_PERIODS: tuple[str, ...] = ("1h", "h4")
#: 规则页 C3a：交易池只能来自这四个交易所（不含 INE、CFFEX）。
PERMITTED_EXCHANGES: tuple[str, ...] = ("SHFE", "DCE", "CZCE", "GFEX")
#: 设计 §7.2：三种成本情景。
SCENARIO_NAMES: tuple[str, ...] = ("base", "stress", "extreme")
#: 设计 §7.2 + 规则页 Q8：徽商期货 [broker] 的固定数值（使用者确认，AI 不得修改）。
BROKER_NAME = "徽商期货"
BROKER_FEE_RATIO = 0.0001
BROKER_CLOSE_TODAY_MULT = 3.0
BROKER_MARGIN_ADD = 0.01
BROKER_FEE_FLOOR = "exchange"

SETTINGS_FILE = "settings.toml"
UNIVERSE_FILE = "universe.toml"
STRATEGIES_FILE = "strategies.toml"
COSTS_FILE = "costs.toml"


class ConfigError(ValueError):
    """配置结构、类型或不可变约束校验失败（设计 §2.5、规则页第四节）。"""


# ---------------------------------------------------------------------------
# 基础类型校验
# ---------------------------------------------------------------------------


def _fail(path: str, msg: str) -> None:
    raise ConfigError(f"{path}: {msg}")


def _num(path: str, value: Any, *, allow_nan: bool = False) -> float:
    """数值（int 或 float）。除设计允许的缺失值外一律拒绝 nan/inf。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(path, f"类型错误，需要数值，实际 {type(value).__name__}")
    out = float(value)
    if math.isnan(out):
        if not allow_nan:
            _fail(path, "不允许 nan")
        return out
    if math.isinf(out):
        _fail(path, "不允许 inf")
    return out


def _int(path: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(path, f"类型错误，需要整数，实际 {type(value).__name__}")
    return value


def _bool(path: str, value: Any) -> bool:
    if not isinstance(value, bool):
        _fail(path, f"类型错误，需要布尔值，实际 {type(value).__name__}")
    return value


def _str(path: str, value: Any, choices: tuple[str, ...] | None = None) -> str:
    if not isinstance(value, str):
        _fail(path, f"类型错误，需要字符串，实际 {type(value).__name__}")
    if choices is not None and value not in choices:
        _fail(path, f"取值 {value!r} 不在允许范围 {list(choices)}")
    return value


def _str_tuple(path: str, value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        _fail(path, "类型错误，需要字符串列表")
    return tuple(value)


def _int_pairs(path: str, value: Any) -> tuple[tuple[int, int], ...]:
    if not isinstance(value, list):
        _fail(path, "类型错误，需要 [下限, 上限] 的列表")
    out: list[tuple[int, int]] = []
    for i, item in enumerate(value):
        if not isinstance(item, list) or len(item) != 2:
            _fail(f"{path}[{i}]", "需要两个元素 [E_ref 下限, 最大持仓品种数]")
        out.append((_int(f"{path}[{i}][0]", item[0]), _int(f"{path}[{i}][1]", item[1])))
    return tuple(out)


def _table(
    data: Any,
    schema: Mapping[str, Callable[[str, Any], Any]],
    path: str,
    optional: Mapping[str, Callable[[str, Any], Any]] | None = None,
) -> dict[str, Any]:
    """按 schema 校验一张表：未知键、缺失键、类型错误一律报错（设计 §2.5）。"""
    if not isinstance(data, dict):
        _fail(path, f"类型错误，需要表，实际 {type(data).__name__}")
    optional = optional or {}
    unknown = sorted(set(data) - set(schema) - set(optional))
    if unknown:
        _fail(path, f"未知键 {unknown}")
    missing = sorted(set(schema) - set(data))
    if missing:
        _fail(path, f"缺失键 {missing}")
    out: dict[str, Any] = {key: spec(f"{path}.{key}", data[key]) for key, spec in schema.items()}
    for key, spec in optional.items():
        out[key] = spec(f"{path}.{key}", data[key]) if key in data else None
    return out


# ---------------------------------------------------------------------------
# 不可变配置对象（设计 §2.5）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RuntimeCfg:
    """设计 §2.5 [runtime]：运行模式只由命令行 --mode 决定，不写入配置。"""

    timezone: str
    restart_times: tuple[str, ...]
    maintenance_window: tuple[str, ...]


@dataclass(frozen=True)
class AccountCfg:
    """设计 §2.5 [account]：只保存环境变量名（规则页 K13）。"""

    tq_user_env: str
    tq_pass_env: str
    broker_id_env: str
    account_id_env: str
    account_pass_env: str


@dataclass(frozen=True)
class PositionCfg:
    """设计 §2.5 [position]、§4.4 资金档位（C2、C3）。"""

    lots_per_product: int
    max_products_tiers: tuple[tuple[int, int], ...]
    caution_max_products: int
    conditional_max_products: int
    max_products_cap: int


@dataclass(frozen=True)
class RiskCfg:
    """设计 §2.5 [risk]、§4.4 E_ref 与比例限额（C3、C4）。"""

    equity_ref_days: int
    per_trade_pct: float
    caution_r_pct: float
    pool_feasible_ratio: float
    per_lot_margin_pct: float
    pool_margin_exit_mult: float
    pool_exit_days: int
    heat_pct: float
    caution_heat_pct: float
    margin_target_pct: float
    margin_hard_pct: float
    available_min_pct: float
    daily_loss_pct: float
    min_stop_ticks: int
    max_spread_ticks: int
    quote_fresh_seconds: int
    limit_distance_atr: float
    open_delay_seconds: int
    roll_block_oi_ratio: float
    holiday_min_closed_days: int
    risk_ratio_halt: float
    risk_ratio_reduce: float


@dataclass(frozen=True)
class GuardCfg:
    """设计 §2.5 [guard]、§4.7 账户风控状态机（C6）。"""

    caution_dd: float
    halt_dd: float
    flatten_dd: float
    recover_dd: float
    halt_cooldown_days: int
    halt_rearm_extra_dd: float
    strategy_loss_demote: int
    strategy_loss_pause: int
    strategy_resume_shadow_r: float
    bt_lock_days: int


@dataclass(frozen=True)
class StopsCfg:
    """设计 §2.5 [stops]、§4.6 止损框架（C5）。"""

    atr_period: int
    initial_atr_mult: float
    min_initial_atr_mult: float
    breakeven_r: float
    chandelier_atr_mult: float
    chandelier_atr_floor: float
    time_stop_mfe_r: float
    cooldown_bars: int
    holiday_exit_time: str
    trigger_confirm_updates: int


@dataclass(frozen=True)
class FuseCfg:
    """设计 §2.5 [fuse]、§4.8 异常熔断。"""

    disconnect_seconds: int
    disconnect_recover_seconds: int
    stale_seconds: int
    reject_limit: int
    spike_atr: float
    open_order_limit: int
    open_cancel_limit: int


@dataclass(frozen=True)
class ExecutionCfg:
    """设计 §2.5 [execution]：下单、撤单、追价与结算延时。"""

    settle_delay_s: int
    open_timeout_s: int
    open_max_reprice: int
    reprice_step_ticks: int
    exit_timeout_s: int
    exit_max_extra_ticks: int
    stop_timeout_s: int
    stop_extra_ticks: int
    abandon_dev_atr: float


@dataclass(frozen=True)
class RollCfg:
    """设计 §2.5 [roll]、§6.2 换月计划。"""

    oi_ratio: float
    confirm_days: int
    forced_offset_days: int
    broker_extra_days: int


@dataclass(frozen=True)
class RegimeCfg:
    """设计 §2.5 [regime]、§5.2 日线方向。"""

    ema_fast: int
    ema_slow: int
    slope_lookback: int
    atr_period: int
    adx_period: int


@dataclass(frozen=True)
class PortfolioCfg:
    """设计 §2.5 [portfolio]、§5.12 信号仲裁。"""

    priority_base: float
    priority_weight: float
    score_weight: float


@dataclass(frozen=True)
class ScheduleCfg:
    """设计 §2.5 [schedule]：日终任务与开盘前任务时点。"""

    preopen_day: str
    eod: str
    daily_report: str
    preopen_night: str
    night_post_close_min: int


@dataclass(frozen=True)
class AlertCfg:
    """设计 §2.5 [alert]：告警通道环境变量名（K13）。"""

    webhooks_env: str
    heartbeat_url_env: str
    dedup_seconds: int


@dataclass(frozen=True)
class SettingsConfig:
    """settings.toml 全部节（设计 §2.5）。"""

    runtime: RuntimeCfg
    account: AccountCfg
    position: PositionCfg
    risk: RiskCfg
    guard: GuardCfg
    stops: StopsCfg
    fuse: FuseCfg
    execution: ExecutionCfg
    roll: RollCfg
    regime: RegimeCfg
    portfolio: PortfolioCfg
    schedule: ScheduleCfg
    alert: AlertCfg


@dataclass(frozen=True)
class PoolCfg:
    """设计 §2.5 [pool]、§4.1 全市场动态交易池（C3a）。"""

    mode: str
    permitted_exchanges: tuple[str, ...]
    excluded_products: tuple[str, ...]
    disable_products: tuple[str, ...]
    benchmark: tuple[str, ...]


@dataclass(frozen=True)
class UniverseRulesCfg:
    """设计 §2.5 [rules]、§4.2 每日入池筛选阈值。"""

    min_days_to_expiry: int
    liq_window_days: int
    liq_active: int
    liq_exclude: int
    feasible_atr_mult: float
    feasible_slip_ticks: int
    min_atr_ticks: float
    limit_lock_lookback_days: int
    limit_lock_exclude_days: int
    limit_lock_tol_ticks: int
    open_limit_abandon_ticks: int
    jump_quantile: float
    jump_window_days: int
    data_clean_days: int
    max_open_min_volume: int


@dataclass(frozen=True)
class CorrelationCfg:
    """设计 §2.5 [correlation]、§4.3 板块与相关性限额。"""

    window_days: int
    pair_threshold: float
    max_per_cluster: int
    max_per_sector: int
    max_per_sector_direction: int


@dataclass(frozen=True)
class ProductCfg:
    """设计 §2.5 [products.*]：交易所、板块、相关性簇与涨跌停幅度。"""

    product: str
    exchange: str
    sector: str
    cluster: str
    limit_pct: float  # 允许 nan：未实测时按"无涨跌停信息"处理（设计 §2.5 缺失值规则）


@dataclass(frozen=True)
class UniverseConfig:
    """universe.toml（设计 §2.5、§4.1–§4.3）。"""

    pool: PoolCfg
    rules: UniverseRulesCfg
    correlation: CorrelationCfg
    products: Mapping[str, ProductCfg]

    def candidate_products(self) -> tuple[str, ...]:
        """候选品种 = 允许交易所内、未被排除/禁用（设计 §4.1、§4.2 规则 9）。"""
        blocked = set(self.pool.excluded_products) | set(self.pool.disable_products)
        return tuple(
            name
            for name, item in self.products.items()
            if item.exchange in self.pool.permitted_exchanges and name not in blocked
        )


@dataclass(frozen=True)
class StrategyCfg:
    """设计 §2.5 单个策略配置：不设品种白名单，作用于全部 ACTIVE 品种。"""

    name: str
    enabled: bool
    scale: str
    max_scale: str
    risk_period: str
    max_slots: int
    priority: int
    allow_open: bool
    term_filter: str
    tunable: tuple[str, ...]
    options: Mapping[str, Any]                    # 策略专属标量（atr_sma_len 等）
    params: Mapping[str, Mapping[str, Any]]       # scale -> 参数表

    @property
    def effective_scale(self) -> str:
        """实际使用尺度 = min(scale, max_scale)（设计 §1.6 overlay 只能收紧、§7.4 第 2 条）。"""
        return self.scale if SCALE_RANK[self.scale] <= SCALE_RANK[self.max_scale] else self.max_scale


@dataclass(frozen=True)
class TermCfg:
    """设计 §2.5 [term]、§5.11 期限结构过滤。"""

    theta_ry: float
    min_next_volume_ratio: float


@dataclass(frozen=True)
class StrategiesConfig:
    """strategies.toml（设计 §2.5、§5.3–§5.11）。"""

    strategies: Mapping[str, StrategyCfg]
    term: TermCfg


@dataclass(frozen=True)
class BrokerCfg:
    """设计 §7.2 [broker]：徽商期货费率规则（规则页 Q8，AI 不得修改数值）。"""

    name: str
    fee_ratio: float
    fee_floor: str
    close_today_mult: float
    margin_add: float
    confirmed: str


@dataclass(frozen=True)
class CostDefaultsCfg:
    """设计 §7.2 [default]：滑点跳数与手续费额外倍数（保留 1.0）。"""

    slip_entry_ticks: int
    slip_exit_ticks: int
    slip_stop_ticks: int
    slip_session_open_extra: int
    fee_markup: float


@dataclass(frozen=True)
class CostScenarioCfg:
    """设计 §7.2 [scenario.*]：滑点倍数、手续费倍数与保证金加收压力。"""

    name: str
    slip_mult: float
    fee_mult: float
    margin_add_stress: float


@dataclass(frozen=True)
class CostProductCfg:
    """设计 §7.2 品种覆盖节：非 nan 值优先于 [broker] 规则。"""

    product: str
    open_fee: float
    close_fee: float
    close_today_fee: float
    broker_margin_rate: float


@dataclass(frozen=True)
class CostsConfig:
    """costs.toml（设计 §7.2）。products 为可选品种覆盖节。"""

    broker: BrokerCfg
    default: CostDefaultsCfg
    scenarios: Mapping[str, CostScenarioCfg]
    products: Mapping[str, CostProductCfg]


@dataclass(frozen=True)
class Config:
    """完整配置（不可变）。source 为配置目录，frozen_dir 为冻结目录（研究模式为空字符串）。"""

    settings: SettingsConfig
    universe: UniverseConfig
    strategies: StrategiesConfig
    costs: CostsConfig
    source: str
    frozen_dir: str
    overlays: tuple[str, ...]


# ---------------------------------------------------------------------------
# settings.toml（设计 §2.5）
# ---------------------------------------------------------------------------

_RUNTIME = {
    "timezone": _str,
    "restart_times": _str_tuple,
    "maintenance_window": _str_tuple,
}
_ACCOUNT = {
    "tq_user_env": _str,
    "tq_pass_env": _str,
    "broker_id_env": _str,
    "account_id_env": _str,
    "account_pass_env": _str,
}
_POSITION = {
    "lots_per_product": _int,
    "max_products_tiers": _int_pairs,
    "caution_max_products": _int,
    "conditional_max_products": _int,
    "max_products_cap": _int,
}
_RISK = {
    "equity_ref_days": _int,
    "per_trade_pct": _num,
    "caution_r_pct": _num,
    "pool_feasible_ratio": _num,
    "per_lot_margin_pct": _num,
    "pool_margin_exit_mult": _num,
    "pool_exit_days": _int,
    "heat_pct": _num,
    "caution_heat_pct": _num,
    "margin_target_pct": _num,
    "margin_hard_pct": _num,
    "available_min_pct": _num,
    "daily_loss_pct": _num,
    "min_stop_ticks": _int,
    "max_spread_ticks": _int,
    "quote_fresh_seconds": _int,
    "limit_distance_atr": _num,
    "open_delay_seconds": _int,
    "roll_block_oi_ratio": _num,
    "holiday_min_closed_days": _int,
    "risk_ratio_halt": _num,
    "risk_ratio_reduce": _num,
}
_GUARD = {
    "caution_dd": _num,
    "halt_dd": _num,
    "flatten_dd": _num,
    "recover_dd": _num,
    "halt_cooldown_days": _int,
    "halt_rearm_extra_dd": _num,
    "strategy_loss_demote": _int,
    "strategy_loss_pause": _int,
    "strategy_resume_shadow_r": _num,
    "bt_lock_days": _int,
}
_STOPS = {
    "atr_period": _int,
    "initial_atr_mult": _num,
    "min_initial_atr_mult": _num,
    "breakeven_r": _num,
    "chandelier_atr_mult": _num,
    "chandelier_atr_floor": _num,
    "time_stop_mfe_r": _num,
    "cooldown_bars": _int,
    "holiday_exit_time": _str,
    "trigger_confirm_updates": _int,
}
_FUSE = {
    "disconnect_seconds": _int,
    "disconnect_recover_seconds": _int,
    "stale_seconds": _int,
    "reject_limit": _int,
    "spike_atr": _num,
    "open_order_limit": _int,
    "open_cancel_limit": _int,
}
_EXECUTION = {
    "settle_delay_s": _int,
    "open_timeout_s": _int,
    "open_max_reprice": _int,
    "reprice_step_ticks": _int,
    "exit_timeout_s": _int,
    "exit_max_extra_ticks": _int,
    "stop_timeout_s": _int,
    "stop_extra_ticks": _int,
    "abandon_dev_atr": _num,
}
_ROLL = {
    "oi_ratio": _num,
    "confirm_days": _int,
    "forced_offset_days": _int,
    "broker_extra_days": _int,
}
_REGIME = {
    "ema_fast": _int,
    "ema_slow": _int,
    "slope_lookback": _int,
    "atr_period": _int,
    "adx_period": _int,
}
_PORTFOLIO = {
    "priority_base": _num,
    "priority_weight": _num,
    "score_weight": _num,
}
_SCHEDULE = {
    "preopen_day": _str,
    "eod": _str,
    "daily_report": _str,
    "preopen_night": _str,
    "night_post_close_min": _int,
}
_ALERT = {
    "webhooks_env": _str,
    "heartbeat_url_env": _str,
    "dedup_seconds": _int,
}
_SETTINGS_SECTIONS: Mapping[str, Callable[[str, Any], Any]] = MappingProxyType(
    {
        "runtime": lambda p, v: _table(v, _RUNTIME, p),
        "account": lambda p, v: _table(v, _ACCOUNT, p),
        "position": lambda p, v: _table(v, _POSITION, p),
        "risk": lambda p, v: _table(v, _RISK, p),
        "guard": lambda p, v: _table(v, _GUARD, p),
        "stops": lambda p, v: _table(v, _STOPS, p),
        "fuse": lambda p, v: _table(v, _FUSE, p),
        "execution": lambda p, v: _table(v, _EXECUTION, p),
        "roll": lambda p, v: _table(v, _ROLL, p),
        "regime": lambda p, v: _table(v, _REGIME, p),
        "portfolio": lambda p, v: _table(v, _PORTFOLIO, p),
        "schedule": lambda p, v: _table(v, _SCHEDULE, p),
        "alert": lambda p, v: _table(v, _ALERT, p),
    }
)


def _parse_settings(data: Any) -> SettingsConfig:
    """settings.toml：未知键/缺失键/类型错误即报错（设计 §2.5）。"""
    root = _table(data, _SETTINGS_SECTIONS, "settings")
    return SettingsConfig(
        runtime=RuntimeCfg(**root["runtime"]),
        account=AccountCfg(**root["account"]),
        position=PositionCfg(**root["position"]),
        risk=RiskCfg(**root["risk"]),
        guard=GuardCfg(**root["guard"]),
        stops=StopsCfg(**root["stops"]),
        fuse=FuseCfg(**root["fuse"]),
        execution=ExecutionCfg(**root["execution"]),
        roll=RollCfg(**root["roll"]),
        regime=RegimeCfg(**root["regime"]),
        portfolio=PortfolioCfg(**root["portfolio"]),
        schedule=ScheduleCfg(**root["schedule"]),
        alert=AlertCfg(**root["alert"]),
    )


# ---------------------------------------------------------------------------
# universe.toml（设计 §2.5、§4.1–§4.3）
# ---------------------------------------------------------------------------

_POOL = {
    "mode": lambda p, v: _str(p, v, ("dynamic",)),
    "permitted_exchanges": _str_tuple,
    "excluded_products": _str_tuple,
    "disable_products": _str_tuple,
    "benchmark": _str_tuple,
}
_UNIVERSE_RULES = {
    "min_days_to_expiry": _int,
    "liq_window_days": _int,
    "liq_active": _int,
    "liq_exclude": _int,
    "feasible_atr_mult": _num,
    "feasible_slip_ticks": _int,
    "min_atr_ticks": _num,
    "limit_lock_lookback_days": _int,
    "limit_lock_exclude_days": _int,
    "limit_lock_tol_ticks": _int,
    "open_limit_abandon_ticks": _int,
    "jump_quantile": _num,
    "jump_window_days": _int,
    "data_clean_days": _int,
    "max_open_min_volume": _int,
}
_CORRELATION = {
    "window_days": _int,
    "pair_threshold": _num,
    "max_per_cluster": _int,
    "max_per_sector": _int,
    "max_per_sector_direction": _int,
}
_PRODUCT = {
    "exchange": _str,
    "sector": _str,
    "cluster": _str,
    "limit_pct": lambda p, v: _num(p, v, allow_nan=True),
}
_UNIVERSE_SECTIONS: Mapping[str, Callable[[str, Any], Any]] = MappingProxyType(
    {
        "pool": lambda p, v: _table(v, _POOL, p),
        "rules": lambda p, v: _table(v, _UNIVERSE_RULES, p),
        "correlation": lambda p, v: _table(v, _CORRELATION, p),
        "products": lambda p, v: v,
    }
)


def _parse_universe(data: Any) -> UniverseConfig:
    """universe.toml：limit_pct 允许 nan，其余键不允许（设计 §2.5 缺失值规则）。"""
    root = _table(data, _UNIVERSE_SECTIONS, "universe")
    if not isinstance(root["products"], dict) or not root["products"]:
        _fail("universe.products", "需要至少一个品种表")
    products: dict[str, ProductCfg] = {}
    for name, raw in root["products"].items():
        if not isinstance(name, str) or not name:
            _fail("universe.products", "品种代码必须是非空字符串")
        table = _table(raw, _PRODUCT, f"universe.products.{name}")
        products[name] = ProductCfg(product=name, **table)
    pool = PoolCfg(**root["pool"])
    for exchange in pool.permitted_exchanges:
        if exchange not in PERMITTED_EXCHANGES:
            _fail("universe.pool.permitted_exchanges", f"C3a：{exchange} 不在 {list(PERMITTED_EXCHANGES)}")
    for name, item in products.items():
        if item.exchange not in pool.permitted_exchanges:
            _fail(
                f"universe.products.{name}.exchange",
                f"C3a：{item.exchange} 不在 permitted_exchanges {list(pool.permitted_exchanges)}",
            )
    blocked = set(pool.excluded_products) | set(pool.disable_products)
    unknown = sorted(blocked - set(products))
    if unknown:
        _fail("universe.pool", f"排除/禁用清单中的品种不在 [products.*]：{unknown}")
    if not pool.benchmark:
        _fail("universe.pool.benchmark", "至少需要一个基准品种（用于快照截止日与数据报告）")
    missing_benchmark = sorted(set(pool.benchmark) - set(products))
    if missing_benchmark:
        _fail("universe.pool.benchmark", f"基准品种不在 [products.*]：{missing_benchmark}")
    return UniverseConfig(
        pool=pool,
        rules=UniverseRulesCfg(**root["rules"]),
        correlation=CorrelationCfg(**root["correlation"]),
        products=MappingProxyType(products),
    )


# ---------------------------------------------------------------------------
# strategies.toml（设计 §2.5、§5.3–§5.11）
# ---------------------------------------------------------------------------


def _period(path: str, value: Any) -> str:
    """信号周期只允许 1H / H4（规则页 C7）。"""
    if not isinstance(value, str) or value not in SIGNAL_PERIODS:
        _fail(path, f"C7：信号周期只允许 {list(SIGNAL_PERIODS)}，实际 {value!r}")
    return value


def _risk_period(path: str, value: Any) -> str:
    """风险标尺周期只允许 1h / h4（规则页 C5）。"""
    if not isinstance(value, str) or value not in RISK_PERIODS:
        _fail(path, f"C5：risk_period 只允许 {list(RISK_PERIODS)}，实际 {value!r}")
    return value


_STRAT_COMMON = {
    "enabled": _bool,
    "scale": lambda p, v: _str(p, v, SCALES),
    "max_scale": lambda p, v: _str(p, v, SCALES),
    "risk_period": _risk_period,
    "max_slots": _int,
    "priority": _int,
    "allow_open": _bool,
    "term_filter": lambda p, v: _str(p, v, TERM_FILTERS),
    "tunable": _str_tuple,
}
_STRAT_EXTRA: Mapping[str, Mapping[str, Callable[[str, Any], Any]]] = MappingProxyType(
    {
        "A": {"atr_sma_len": _int, "oi_lookback": _int, "oi_sma_len": _int},
        "B": {
            "ema_fast": _int,
            "ema_slow": _int,
            "boll_len": _int,
            "boll_k": _num,
            "pullback_upper_atr": _num,
            "invalid_pullback_atr": _num,
            "swing_lookback": _int,
            "stop_buffer_atr": _num,
        },
        "C": {
            "boll_len": _int,
            "boll_k": _num,
            "bbw_rank_len": _int,
            "trigger_atr": _num,
            "m_vol": _num,
            "invalid_q_add": _num,
        },
        "D": {
            "boll_len": _int,
            "rsi_len": _int,
            "theta": _num,
            "trigger_bars": _int,
            "stop_buffer_atr": _num,
            "tp_r": _num,
            "adx_exit_add": _num,
        },
        "E": {"min_active": _int, "ema_d": _int, "ema_1h": _int},
        "G": {"ema_slope_lookback": _int, "stop_buffer_atr": _num},
        "I": {"confirm_days": _int, "ema_1h": _int, "pullback_upper_atr": _num},
        "K": {
            "kc_len": _int,
            "theta": _num,
            "stop_buffer_atr": _num,
            "tp_r": _num,
            "adx_exit_add": _num,
        },
    }
)


_STRAT_PARAMS: Mapping[str, Mapping[str, Callable[[str, Any], Any]]] = MappingProxyType(
    {
        "A": {
            "period": _period,
            "N": _int,
            "k_atr": _num,
            "delta_atr": _num,
            "m_vol": _num,
            "oi_filter": _bool,
            "oi_min": _num,
            "regime": lambda p, v: _str(p, v, REGIME_MODES),
            "theta": _num,
            "T": _int,
        },
        "B": {
            "theta": _num,
            "p_atr": _num,
            "ref": lambda p, v: _str(p, v, PULLBACK_REFS),
            "W": _int,
            "break_prev_high": _bool,
            "max_entries": _int,
            "T": _int,
        },
        "C": {
            "q": _num,
            "L": _int,
            "regime": lambda p, v: _str(p, v, REGIME_MODES),
            "theta": _num,
            "T": _int,
        },
        "D": {
            "sigma": _num,
            "rsi_long": _num,
            "rsi_short": _num,
            "adx_max": _num,
            "T": _int,
        },
        "E": {"L": _int, "K": _int, "mom_min": _num, "T": _int},
        "G": {
            "period": _period,
            "f": _int,
            "s": _int,
            "m": _num,
            "step": _num,
            "cross_window": _int,
            "regime": lambda p, v: _str(p, v, REGIME_MODES),
            "theta": _num,
            "T": _int,
        },
        "I": {
            "theta_c": _num,
            "exit_ratio": _num,
            "entry_window": _int,
            "regime": lambda p, v: _str(p, v, REGIME_MODES),
            "theta": _num,
            "T": _int,
        },
        "K": {
            "k": _num,
            "N": _int,
            "W": _int,
            "adx_max": _num,
            "env": lambda p, v: _str(p, v, K_ENVS),
            "T": _int,
        },
    }
)
_TERM_SCHEMA = {"theta_ry": _num, "min_next_volume_ratio": _num}


def _parse_params(name: str, raw: Any, path: str) -> Mapping[str, Mapping[str, Any]]:
    """三档尺度参数表：八个策略都必须齐全且只允许三档（设计 §5.3–§5.10）。"""
    if not isinstance(raw, dict):
        _fail(path, f"类型错误，需要表，实际 {type(raw).__name__}")
    unknown = sorted(set(raw) - set(SCALES))
    missing = [scale for scale in SCALES if scale not in raw]
    if unknown:
        _fail(path, f"未知尺度 {unknown}")
    if missing:
        _fail(path, f"缺失尺度 {missing}")
    schema = _STRAT_PARAMS[name]
    out: dict[str, Mapping[str, Any]] = {}
    for scale in SCALES:
        out[scale] = MappingProxyType(_table(raw[scale], schema, f"{path}.{scale}"))
    return MappingProxyType(out)


def _parse_strategies(data: Any) -> StrategiesConfig:
    """strategies.toml：无 products 键（C3a），八个策略键逐字按设计 §2.5。"""
    sections: dict[str, Callable[[str, Any], Any]] = {
        name: (lambda p, v: v) for name in STRATEGY_NAMES
    }
    sections["term"] = lambda p, v: _table(v, _TERM_SCHEMA, p)
    root = _table(data, sections, "strategies")
    out: dict[str, StrategyCfg] = {}
    for name in STRATEGY_NAMES:
        path = f"strategies.{name}"
        schema = {**_STRAT_COMMON, **_STRAT_EXTRA[name]}
        table = _table(root[name], schema, path, optional={"params": lambda p, v: v})
        opts = {key: table[key] for key in _STRAT_EXTRA[name]}
        out[name] = StrategyCfg(
            name=name,
            enabled=table["enabled"],
            scale=table["scale"],
            max_scale=table["max_scale"],
            risk_period=table["risk_period"],
            max_slots=table["max_slots"],
            priority=table["priority"],
            allow_open=table["allow_open"],
            term_filter=table["term_filter"],
            tunable=table["tunable"],
            options=MappingProxyType(opts),
            params=_parse_params(name, table["params"], f"{path}.params"),
        )
    return StrategiesConfig(strategies=MappingProxyType(out), term=TermCfg(**root["term"]))


# ---------------------------------------------------------------------------
# costs.toml（设计 §7.2：徽商期货 [broker] 规则）
# ---------------------------------------------------------------------------

_BROKER = {
    "name": _str,
    "fee_ratio": _num,
    "fee_floor": _str,
    "close_today_mult": _num,
    "margin_add": _num,
    "confirmed": _str,
}
_COST_DEFAULT = {
    "slip_entry_ticks": _int,
    "slip_exit_ticks": _int,
    "slip_stop_ticks": _int,
    "slip_session_open_extra": _int,
    "fee_markup": _num,
}
_COST_SCENARIO = {"slip_mult": _num, "fee_mult": _num, "margin_add_stress": _num}
_COST_PRODUCT = {
    "open_fee": lambda p, v: _num(p, v, allow_nan=True),
    "close_fee": lambda p, v: _num(p, v, allow_nan=True),
    "close_today_fee": lambda p, v: _num(p, v, allow_nan=True),
    "broker_margin_rate": lambda p, v: _num(p, v, allow_nan=True),
}


def _check_broker(broker: BrokerCfg) -> None:
    """规则页 Q8： [broker] 的数值必须等于设计 §7.2，AI 不得修改。"""
    errors: list[str] = []
    if broker.name != BROKER_NAME:
        errors.append(f"[broker].name 必须为 {BROKER_NAME!r}，实际 {broker.name!r}")
    if abs(broker.fee_ratio - BROKER_FEE_RATIO) > 1e-12:
        errors.append(f"[broker].fee_ratio 必须为 {BROKER_FEE_RATIO}，实际 {broker.fee_ratio}")
    if broker.fee_floor != BROKER_FEE_FLOOR:
        errors.append(f"[broker].fee_floor 必须为 {BROKER_FEE_FLOOR!r}，实际 {broker.fee_floor!r}")
    if abs(broker.close_today_mult - BROKER_CLOSE_TODAY_MULT) > 1e-12:
        errors.append(
            f"[broker].close_today_mult 必须为 {BROKER_CLOSE_TODAY_MULT}，实际 {broker.close_today_mult}"
        )
    if abs(broker.margin_add - BROKER_MARGIN_ADD) > 1e-12:
        errors.append(f"[broker].margin_add 必须为 {BROKER_MARGIN_ADD}，实际 {broker.margin_add}")
    if errors:
        raise ConfigError("costs：" + "；".join(errors) + "（设计 §7.2、规则页 Q8）")


def _parse_costs(data: Any, universe: UniverseConfig) -> CostsConfig:
    """costs.toml：[broker] 不得为 nan；品种覆盖节允许 nan（设计 §7.2）。"""
    if not isinstance(data, dict):
        _fail("costs", f"类型错误，需要表，实际 {type(data).__name__}")
    unknown = sorted(set(data) - {"broker", "default", "scenario", "products"})
    if unknown:
        _fail("costs", f"未知键 {unknown}")
    for key in ("broker", "default", "scenario"):
        if key not in data:
            _fail("costs", f"缺失键 {key!r}")
    broker = BrokerCfg(**_table(data["broker"], _BROKER, "costs.broker"))
    _check_broker(broker)
    default = CostDefaultsCfg(**_table(data["default"], _COST_DEFAULT, "costs.default"))
    scenarios_raw = data["scenario"]
    if not isinstance(scenarios_raw, dict):
        _fail("costs.scenario", "类型错误，需要表")
    missing_scen = [name for name in SCENARIO_NAMES if name not in scenarios_raw]
    unknown_scen = sorted(set(scenarios_raw) - set(SCENARIO_NAMES))
    if missing_scen:
        _fail("costs.scenario", f"缺失键 {missing_scen}")
    if unknown_scen:
        _fail("costs.scenario", f"未知键 {unknown_scen}")
    scenarios = {
        name: CostScenarioCfg(
            name=name, **_table(scenarios_raw[name], _COST_SCENARIO, f"costs.scenario.{name}")
        )
        for name in SCENARIO_NAMES
    }
    overrides_raw = data.get("products", {})
    if not isinstance(overrides_raw, dict):
        _fail("costs.products", "类型错误，需要表")
    overrides: dict[str, CostProductCfg] = {}
    unknown_products = sorted(set(overrides_raw) - set(universe.products))
    if unknown_products:
        _fail("costs.products", f"品种不在 universe.toml 中：{unknown_products}")
    for name, raw in overrides_raw.items():
        table = _table(raw, _COST_PRODUCT, f"costs.products.{name}")
        overrides[name] = CostProductCfg(product=name, **table)
    return CostsConfig(
        broker=broker,
        default=default,
        scenarios=MappingProxyType(scenarios),
        products=MappingProxyType(overrides),
    )


# ---------------------------------------------------------------------------
# 不可变约束（规则页第四节 C2–C7）
# ---------------------------------------------------------------------------


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise ConfigError(msg)


def validate_constraints(cfg: Config) -> None:
    """校验规则页第四节 C2–C7 与设计附加限制，越界即抛 ConfigError（含约束编号）。"""
    s = cfg.settings
    pos, risk, guard, stops = s.position, s.risk, s.guard, s.stops

    # C2：单一品种最多 1 手
    _require(pos.lots_per_product == 1, f"C2：position.lots_per_product 必须为 1，实际 {pos.lots_per_product}")

    # C3：全局同时持仓 ≤ 4 个品种、总保证金目标与硬上限
    caps = [cap for _, cap in pos.max_products_tiers]
    _require(bool(caps), "C3：position.max_products_tiers 不能为空")
    _require(all(1 <= cap <= 4 for cap in caps), f"C3：max_products_tiers 的上限必须 1..4，实际 {caps}")
    _require(1 <= pos.caution_max_products <= 4, f"C3：caution_max_products 必须 1..4，实际 {pos.caution_max_products}")
    _require(
        1 <= pos.conditional_max_products <= 4,
        f"C3：conditional_max_products 必须 1..4，实际 {pos.conditional_max_products}",
    )
    _require(1 <= pos.max_products_cap <= 4, f"C3：max_products_cap 必须 1..4，实际 {pos.max_products_cap}")
    _require(
        pos.max_products_cap <= max(caps),
        f"C3：max_products_cap {pos.max_products_cap} 超过档位上限 {max(caps)}",
    )
    _require(risk.margin_target_pct <= 0.45, f"C3：margin_target_pct 不得高于 0.45，实际 {risk.margin_target_pct}")
    _require(risk.margin_hard_pct <= 0.50, f"C3：margin_hard_pct 不得高于 0.50，实际 {risk.margin_hard_pct}")
    _require(risk.margin_target_pct <= risk.margin_hard_pct, "C3：margin_target_pct 不得高于 margin_hard_pct")

    # C4：单手保证金与单笔风险的资金比例
    _require(
        risk.per_lot_margin_pct <= 0.1667,
        f"C4：per_lot_margin_pct 不得高于 0.1667，实际 {risk.per_lot_margin_pct}",
    )
    _require(risk.per_trade_pct <= 0.02, f"C4：per_trade_pct 不得高于 0.02，实际 {risk.per_trade_pct}")
    _require(
        risk.caution_r_pct <= risk.per_trade_pct,
        f"C4：caution_r_pct {risk.caution_r_pct} 不得高于 per_trade_pct {risk.per_trade_pct}",
    )
    _require(
        0.0 < risk.pool_feasible_ratio <= 1.0,
        f"C4：pool_feasible_ratio 必须在 (0, 1]，实际 {risk.pool_feasible_ratio}",
    )

    # C5：止损参数
    _require(stops.initial_atr_mult <= 2.0, f"C5：initial_atr_mult 不得高于 2.0，实际 {stops.initial_atr_mult}")
    _require(
        stops.min_initial_atr_mult >= 1.0,
        f"C5：min_initial_atr_mult 不得低于 1.0，实际 {stops.min_initial_atr_mult}",
    )
    _require(
        stops.min_initial_atr_mult <= stops.initial_atr_mult,
        f"C5：min_initial_atr_mult {stops.min_initial_atr_mult} 不得高于 initial_atr_mult {stops.initial_atr_mult}",
    )
    _require(stops.breakeven_r == 1.5, f"C5：breakeven_r 必须为 1.5，实际 {stops.breakeven_r}")
    _require(
        stops.chandelier_atr_mult == 2.5,
        f"C5：chandelier_atr_mult 必须为 2.5，实际 {stops.chandelier_atr_mult}",
    )

    # C6：账户风控阈值
    _require(guard.caution_dd <= 0.07, f"C6：caution_dd 不得高于 0.07，实际 {guard.caution_dd}")
    _require(guard.halt_dd <= 0.12, f"C6：halt_dd 不得高于 0.12，实际 {guard.halt_dd}")
    _require(guard.flatten_dd <= 0.18, f"C6：flatten_dd 不得高于 0.18，实际 {guard.flatten_dd}")
    _require(
        guard.recover_dd < guard.caution_dd < guard.halt_dd < guard.flatten_dd,
        "C6：必须满足 recover_dd < caution_dd < halt_dd < flatten_dd，实际 "
        f"{guard.recover_dd}/{guard.caution_dd}/{guard.halt_dd}/{guard.flatten_dd}",
    )

    # C5/C7：每个策略的风险标尺与信号周期（解析阶段已限制取值，这里复核并检查尺度顺序）
    for name, strat in cfg.strategies.strategies.items():
        _require(strat.risk_period in RISK_PERIODS, f"C5：strategies.{name}.risk_period={strat.risk_period!r}")
        for scale, params in strat.params.items():
            period = params.get("period")
            if period is not None:
                _require(
                    period in SIGNAL_PERIODS,
                    f"C7：strategies.{name}.params.{scale}.period={period!r} 不属于 {list(SIGNAL_PERIODS)}",
                )
        _require(
            bool(cfg.overlays) or SCALE_RANK[strat.scale] <= SCALE_RANK[strat.max_scale],
            f"strategies.{name}.scale={strat.scale} 比 max_scale={strat.max_scale} 更激进（设计 §1.6 只能收紧）",
        )
        _require(
            len(strat.tunable) <= 4,
            f"strategies.{name}.tunable 可调参数不得超过 4 个（设计 §7.4 第 3 条），实际 {list(strat.tunable)}",
        )
        # 设计 §2.5：D 的空头阈值恒等于 100 − 多头阈值
        if name == "D":
            for scale, params in strat.params.items():
                _require(
                    abs(float(params["rsi_short"]) - (100.0 - float(params["rsi_long"]))) < 1e-9,
                    f"strategies.D.params.{scale}.rsi_short 必须等于 100 − rsi_long",
                )

    # 设计附加限制（第 1 号指令二.1）
    _require(risk.heat_pct <= 0.08, f"heat_pct 不得高于 0.08，实际 {risk.heat_pct}")
    _require(risk.caution_heat_pct <= risk.heat_pct, "caution_heat_pct 不得高于 heat_pct")
    lows = [low for low, _ in pos.max_products_tiers]
    _require(
        lows == sorted(lows) and len(set(lows)) == len(lows),
        f"max_products_tiers 的 E_ref 下限必须严格递增，实际 {lows}",
    )


def _build(raw: Mapping[str, Any], *, source: str, frozen_dir: str = "", overlays: tuple[str, ...] = ()) -> Config:
    """由已读入的四份 TOML 组装并校验配置。"""
    for key in ("settings", "universe", "strategies", "costs"):
        if key not in raw:
            raise ConfigError(f"缺少配置文件：{key}.toml")
    settings = _parse_settings(raw["settings"])
    universe = _parse_universe(raw["universe"])
    strategies = _parse_strategies(raw["strategies"])
    costs = _parse_costs(raw["costs"], universe)
    cfg = Config(
        settings=settings,
        universe=universe,
        strategies=strategies,
        costs=costs,
        source=source,
        frozen_dir=frozen_dir,
        overlays=overlays,
    )
    validate_constraints(cfg)
    return cfg


# ---------------------------------------------------------------------------
# 读取与冻结校验（设计 §1.6）
# ---------------------------------------------------------------------------


def _read_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ConfigError(f"缺少配置文件：{path}")
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: TOML 解析失败：{exc}") from exc


def read_config_dir(config_dir: str | Path) -> dict[str, Any]:
    """读入四份配置文件（原始 dict，尚未校验）。"""
    base = Path(config_dir)
    return {
        "settings": _read_toml(base / SETTINGS_FILE),
        "universe": _read_toml(base / UNIVERSE_FILE),
        "strategies": _read_toml(base / STRATEGIES_FILE),
        "costs": _read_toml(base / COSTS_FILE),
    }


def compute_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_sha256sums(frozen_dir: str | Path, required: tuple[str, ...] = FROZEN_FILES) -> dict[str, str]:
    """校验冻结目录的 SHA256SUMS：格式、文件存在性、哈希一致性与覆盖范围（设计 §1.6）。"""
    frozen = Path(frozen_dir)
    if not frozen.is_dir():
        raise ConfigError(f"冻结目录不存在：{frozen}")
    sums_path = frozen / "SHA256SUMS"
    if not sums_path.is_file():
        raise ConfigError(f"缺少冻结清单：{sums_path}")
    sums: dict[str, str] = {}
    for lineno, raw in enumerate(sums_path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 2:
            raise ConfigError(f"{sums_path} 第 {lineno} 行格式错误，需要 `<sha256> <相对路径>`")
        digest, rel = parts[0].lower(), parts[1].lstrip("*").replace("\\", "/")
        if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise ConfigError(f"{sums_path} 第 {lineno} 行的 SHA256 非法")
        if rel in sums and sums[rel] != digest:
            raise ConfigError(f"{sums_path} 第 {lineno} 行与之前记录的 {rel} 哈希冲突")
        sums[rel] = digest
    for rel, digest in sums.items():
        target = frozen / rel
        if not target.is_file():
            raise ConfigError(f"冻结文件缺失：{rel}")
        actual = compute_sha256(target)
        if actual != digest:
            raise ConfigError(f"冻结文件 SHA256 不一致：{rel}（清单 {digest[:12]}…，实际 {actual[:12]}…）")
    missing = [name for name in required if name not in sums]
    if missing:
        raise ConfigError(f"SHA256SUMS 未覆盖冻结清单文件：{missing}")
    return sums


# ---------------------------------------------------------------------------
# overlay 叠加与加载入口（设计 §1.6）
# ---------------------------------------------------------------------------


def _apply_overlay(raw: dict[str, Any], cfg: Config, data: Any, path: Path) -> None:
    """把一份 overlay 合入原始 dict，逐键校验"只能收紧"（设计 §1.6）。

    节名写成"目标文件名.节名"，允许的键仅有 [settings.position].max_products_cap、
    [strategies.<X>].allow_open、[strategies.<X>].max_scale、[universe.pool].disable_products。
    """
    label = str(path)
    if not isinstance(data, dict):
        _fail(label, f"overlay 必须是表，实际 {type(data).__name__}")
    unknown = sorted(set(data) - {"settings", "strategies", "universe"})
    if unknown:
        _fail(label, f"overlay 不允许的段 {unknown}")
    if "settings" in data:
        section = data["settings"]
        if not isinstance(section, dict) or set(section) != {"position"}:
            _fail(f"{label}.settings", "overlay 只允许 [settings.position]")
        position = section["position"]
        if not isinstance(position, dict):
            _fail(f"{label}.settings.position", "需要表")
        bad = sorted(set(position) - {"max_products_cap"})
        if bad:
            _fail(f"{label}.settings.position", f"overlay 不允许的键 {bad}")
        cap = _int(f"{label}.settings.position.max_products_cap", position["max_products_cap"])
        current = int(cfg.settings.position.max_products_cap)
        if cap < 1 or cap > 4:
            _fail(f"{label}.settings.position.max_products_cap", "取值必须在 1..4（C3）")
        if cap > current:
            _fail(f"{label}.settings.position.max_products_cap", f"overlay 只能收紧：{cap} > 当前上限 {current}")
        raw["settings"]["position"]["max_products_cap"] = cap
    if "strategies" in data:
        section = data["strategies"]
        if not isinstance(section, dict):
            _fail(f"{label}.strategies", "需要表")
        for name, values in section.items():
            if name not in STRATEGY_NAMES:
                _fail(f"{label}.strategies", f"未知策略 {name!r}")
            if not isinstance(values, dict):
                _fail(f"{label}.strategies.{name}", "需要表")
            base = cfg.strategies.strategies[name]
            for key, value in values.items():
                if key == "allow_open":
                    _bool(f"{label}.strategies.{name}.allow_open", value)
                    if value:
                        _fail(f"{label}.strategies.{name}.allow_open", "overlay 只能把 allow_open 由 true 改为 false")
                    raw["strategies"][name]["allow_open"] = False
                elif key == "max_scale":
                    scale = _str(f"{label}.strategies.{name}.max_scale", value, SCALES)
                    if SCALE_RANK[scale] > SCALE_RANK[base.max_scale]:
                        _fail(
                            f"{label}.strategies.{name}.max_scale",
                            f"overlay 只能向保守移动：{scale} 比当前 {base.max_scale} 更激进",
                        )
                    raw["strategies"][name]["max_scale"] = scale
                else:
                    _fail(f"{label}.strategies.{name}", f"overlay 不允许的键 {key!r}")
    if "universe" in data:
        section = data["universe"]
        if not isinstance(section, dict) or set(section) != {"pool"}:
            _fail(f"{label}.universe", "overlay 只允许 [universe.pool]")
        pool = section["pool"]
        if not isinstance(pool, dict):
            _fail(f"{label}.universe.pool", "需要表")
        bad = sorted(set(pool) - {"disable_products"})
        if bad:
            _fail(f"{label}.universe.pool", f"overlay 不允许的键 {bad}")
        names = _str_tuple(f"{label}.universe.pool.disable_products", pool["disable_products"])
        unknown_names = sorted(set(names) - set(cfg.universe.products))
        if unknown_names:
            _fail(f"{label}.universe.pool.disable_products", f"未知品种 {unknown_names}")
        merged = sorted(set(cfg.universe.pool.disable_products) | set(names))
        raw["universe"]["pool"]["disable_products"] = merged


def load_research(config_dir: str | Path) -> Config:
    """研究与回测使用 config/ 原始配置（不做冻结校验，设计 §1.6）。"""
    base = Path(config_dir)
    return _build(read_config_dir(base), source=str(base))


def build_from_raw(raw: Mapping[str, Any], *, source: str = "") -> Config:
    """由已读入的四份 TOML 组装配置（供研究期参数扰动与诊断运行使用，仍执行全部校验）。"""
    return _build(dict(raw), source=source)


def load_runtime(frozen_dir: str | Path, overlay_dir: str | Path | None = None) -> Config:
    """运行时配置：冻结目录（校验 SHA256SUMS）+ config/overlay_*.toml 收紧叠加（设计 §1.6）。"""
    frozen = Path(frozen_dir)
    verify_sha256sums(frozen)
    raw = read_config_dir(frozen / "config")
    cfg = _build(raw, source=str(frozen / "config"), frozen_dir=str(frozen))
    applied: list[str] = []
    if overlay_dir is not None:
        for path in sorted(Path(overlay_dir).glob("overlay_*.toml")):
            data = _read_toml(path)
            _apply_overlay(raw, cfg, data, path)
            applied.append(str(path))
            cfg = _build(
                raw,
                source=str(frozen / "config"),
                frozen_dir=str(frozen),
                overlays=tuple(applied),
            )
    return cfg


def load_config(config_dir: str | Path, frozen_dir: str | Path | None = None) -> Config:
    """统一入口（verify_progress V11 调用）：无冻结目录按研究配置加载，否则按运行时规则加载。"""
    if frozen_dir is None or str(frozen_dir) == "":
        return load_research(config_dir)
    return load_runtime(frozen_dir, config_dir)
