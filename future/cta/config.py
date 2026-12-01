"""配置加载与校验：读取 config/*.toml（冻结副本 + overlay），校验键名、类型与不可变约束，生成不可变配置对象。

设计 §2.5 配置结构、§1.6 运行时配置叠加与冻结清单、§4.4 资金档位、§7.2 成本结构。
规则页第四节不可变约束 C2–C7 在加载时强制校验，越界即抛 ConfigError 并写明约束编号。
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
    "cta/portfolio.py",
    "cta/strategies/base.py",
    "cta/strategies/a_breakout.py",
    "cta/strategies/b_pullback.py",
    "cta/strategies/c_squeeze.py",
    "cta/strategies/d_meanrev.py",
    "cta/strategies/e_xsmom.py",
    "cta/data/roll.py",
    "cta/data/bars.py",
    "cta/data/term.py",
)

#: 设计 §2.5 runtime.mode 取值范围。
MODES: tuple[str, ...] = ("research", "backtest", "verify", "paper", "shadow", "live")
#: 设计 §5.11 尺度，按保守程度排序（索引越小越保守）。
SCALES: tuple[str, ...] = ("conservative", "normal", "aggressive")
#: 策略 scale 到保守程度的映射（设计 §5.11）。
SCALE_RANK: Mapping[str, int] = MappingProxyType({name: i for i, name in enumerate(SCALES)})
STRATEGY_NAMES: tuple[str, ...] = ("A", "B", "C", "D", "E")
TERM_FILTERS: tuple[str, ...] = ("off", "veto", "damp")
REGIME_MODES: tuple[str, ...] = ("same", "not_against", "off")
PULLBACK_REFS: tuple[str, ...] = ("ema20", "ema20_or_boll")
FEE_TYPES: tuple[str, ...] = ("per_lot", "ratio")
SIGNAL_PERIODS: tuple[str, ...] = ("1h", "h4")  # C7：只允许 1H 与 H4 信号周期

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
            _fail(f"{path}[{i}]", "需要两个元素 [动态权益下限, 最大持仓品种数]")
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
    mode: str
    timezone: str
    restart_times: tuple[str, ...]
    maintenance_window: tuple[str, ...]


@dataclass(frozen=True)
class AccountCfg:
    tq_user_env: str
    tq_pass_env: str
    broker_id_env: str
    account_id_env: str
    account_pass_env: str


@dataclass(frozen=True)
class PositionCfg:
    lots_per_product: int
    max_products_tiers: tuple[tuple[int, int], ...]
    caution_max_products: int
    conditional_max_products: int
    max_products_cap: int | None = None  # 仅由 overlay 收紧（设计 §1.6）


@dataclass(frozen=True)
class RiskCfg:
    per_trade_cap: float
    per_trade_pct: float
    caution_r_max: float
    pool_feasible_risk: float
    heat_pct: float
    caution_heat_pct: float
    margin_target_pct: float
    margin_hard_pct: float
    per_lot_margin_cap: float
    available_min_pct: float
    daily_loss_pct: float
    min_stop_ticks: int
    min_stop_atr: float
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
    caution_dd: float
    halt_dd: float
    flatten_dd: float
    recover_dd: float
    halt_cooldown_days: int
    halt_rearm_extra_dd: float
    strategy_loss_demote: int
    strategy_loss_pause: int
    strategy_resume_shadow_r: float


@dataclass(frozen=True)
class StopsCfg:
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
    disconnect_seconds: int
    disconnect_recover_seconds: int
    stale_seconds: int
    reject_limit: int
    spike_atr: float
    open_order_limit: int
    open_cancel_limit: int


@dataclass(frozen=True)
class ExecutionCfg:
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
    oi_ratio: float
    confirm_days: int
    forced_offset_days: int
    broker_extra_days: int


@dataclass(frozen=True)
class RegimeCfg:
    ema_fast: int
    ema_slow: int
    slope_lookback: int
    atr_period: int
    adx_period: int


@dataclass(frozen=True)
class PortfolioCfg:
    priority_base: float
    priority_weight: float
    score_weight: float


@dataclass(frozen=True)
class ScheduleCfg:
    preopen_day: str
    eod: str
    daily_report: str
    preopen_night: str
    night_post_close_min: int


@dataclass(frozen=True)
class AlertCfg:
    webhooks_env: str
    heartbeat_url_env: str
    dedup_seconds: int


@dataclass(frozen=True)
class SettingsConfig:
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
    core: tuple[str, ...]
    extended: tuple[str, ...]
    enabled_extended: tuple[str, ...]
    disable_products: tuple[str, ...]


@dataclass(frozen=True)
class UniverseRulesCfg:
    min_days_to_expiry: int
    liq_window_days: int
    liq_active: int
    liq_exclude: int
    feasible_atr_mult: float
    feasible_slip_ticks: int
    min_atr_ticks: float
    limit_lock_lookback_days: int
    limit_lock_exclude_days: int
    data_clean_days: int
    max_open_min_volume: int


@dataclass(frozen=True)
class CorrelationCfg:
    window_days: int
    merge_threshold: float


@dataclass(frozen=True)
class ProductCfg:
    product: str
    exchange: str
    sector: str
    cluster: str
    limit_pct: float  # 允许 nan：第 6 步 P3 实测写入（设计 §2.5 缺失值规则）


@dataclass(frozen=True)
class UniverseConfig:
    pool: PoolCfg
    rules: UniverseRulesCfg
    correlation: CorrelationCfg
    products: Mapping[str, ProductCfg]

    def enabled_products(self) -> tuple[str, ...]:
        """当前启用的品种：核心池 + 已启用扩展池 − 禁用清单（设计 §4.1）。"""
        names = list(self.pool.core) + list(self.pool.enabled_extended)
        return tuple(name for name in names if name not in self.pool.disable_products)


@dataclass(frozen=True)
class StrategyCfg:
    name: str
    enabled: bool
    scale: str | None
    products: tuple[str, ...]
    max_slots: int | None
    priority: int | None
    allow_open: bool | None
    term_filter: str | None
    tunable: tuple[str, ...]
    options: Mapping[str, Any]                    # 策略专属标量（atr_sma_len 等）
    params: Mapping[str, Mapping[str, Any]]       # scale -> 参数表


@dataclass(frozen=True)
class TermCfg:
    theta_ry: float
    min_next_volume_ratio: float


@dataclass(frozen=True)
class StrategiesConfig:
    strategies: Mapping[str, StrategyCfg]
    term: TermCfg


@dataclass(frozen=True)
class CostDefaultsCfg:
    slip_entry_ticks: int
    slip_exit_ticks: int
    slip_stop_ticks: int
    slip_session_open_extra: int
    fee_markup: float
    margin_markup: float


@dataclass(frozen=True)
class CostScenarioCfg:
    name: str
    slip_mult: float
    fee_mult: float


@dataclass(frozen=True)
class CostProductCfg:
    product: str
    fee_type: str
    open_fee: float
    close_fee: float
    close_today_fee: float
    broker_margin_rate: float


@dataclass(frozen=True)
class CostsConfig:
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
    "mode": lambda p, v: _str(p, v, MODES),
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
}
_POSITION_OPTIONAL = {"max_products_cap": _int}
_RISK = {
    "per_trade_cap": _num,
    "per_trade_pct": _num,
    "caution_r_max": _num,
    "pool_feasible_risk": _num,
    "heat_pct": _num,
    "caution_heat_pct": _num,
    "margin_target_pct": _num,
    "margin_hard_pct": _num,
    "per_lot_margin_cap": _num,
    "available_min_pct": _num,
    "daily_loss_pct": _num,
    "min_stop_ticks": _int,
    "min_stop_atr": _num,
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

def _parse_settings(data: Any) -> SettingsConfig:
    """settings.toml：未知键/缺失键/类型错误即报错（设计 §2.5）。"""
    root = _table(
        data,
        {
            "runtime": lambda p, v: _table(v, _RUNTIME, p),
            "account": lambda p, v: _table(v, _ACCOUNT, p),
            "position": lambda p, v: _table(v, _POSITION, p, _POSITION_OPTIONAL),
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
        },
        "settings",
    )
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
    "core": _str_tuple,
    "extended": _str_tuple,
    "enabled_extended": _str_tuple,
    "disable_products": _str_tuple,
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
    "data_clean_days": _int,
    "max_open_min_volume": _int,
}
_CORRELATION = {"window_days": _int, "merge_threshold": _num}
_PRODUCT = {
    "exchange": _str,
    "sector": _str,
    "cluster": _str,
    "limit_pct": lambda p, v: _num(p, v, allow_nan=True),
}


def _parse_universe(data: Any) -> UniverseConfig:
    """universe.toml：limit_pct 允许 nan，其余键不允许（设计 §2.5 缺失值规则）。"""
    root = _table(
        data,
        {
            "pool": lambda p, v: _table(v, _POOL, p),
            "rules": lambda p, v: _table(v, _UNIVERSE_RULES, p),
            "correlation": lambda p, v: _table(v, _CORRELATION, p),
            "products": lambda p, v: v,
        },
        "universe",
    )
    if not isinstance(root["products"], dict) or not root["products"]:
        _fail("universe.products", "需要至少一个品种表")
    products: dict[str, ProductCfg] = {}
    for name, raw in root["products"].items():
        if not isinstance(name, str) or not name:
            _fail("universe.products", "品种代码必须是非空字符串")
        table = _table(raw, _PRODUCT, f"universe.products.{name}")
        products[name] = ProductCfg(product=name, **table)
    pool = PoolCfg(**root["pool"])
    known = set(pool.core) | set(pool.extended)
    unknown = sorted(set(products) - known)
    missing = sorted(known - set(products))
    if unknown:
        _fail("universe.products", f"品种不在 §4.1 池中：{unknown}")
    if missing:
        _fail("universe.products", f"缺少 §4.1 品种：{missing}")
    for name in pool.enabled_extended:
        if name not in pool.extended:
            _fail("universe.pool.enabled_extended", f"{name} 不是扩展池品种")
    for name in pool.disable_products:
        if name not in known:
            _fail("universe.pool.disable_products", f"{name} 不在品种池中")
    return UniverseConfig(
        pool=pool,
        rules=UniverseRulesCfg(**root["rules"]),
        correlation=CorrelationCfg(**root["correlation"]),
        products=MappingProxyType(products),
    )


# ---------------------------------------------------------------------------
# strategies.toml（设计 §2.5、§5.3–§5.9）
# ---------------------------------------------------------------------------

def _period(path: str, value: Any) -> str:
    """信号周期只允许 1H / H4（规则页 C7）。"""
    if not isinstance(value, str) or value not in SIGNAL_PERIODS:
        _fail(path, f"C7：信号周期只允许 {list(SIGNAL_PERIODS)}，实际 {value!r}")
    return value


_STRAT_COMMON = {
    "enabled": _bool,
    "scale": lambda p, v: _str(p, v, SCALES),
    "products": _str_tuple,
    "max_slots": _int,
    "priority": _int,
    "allow_open": _bool,
    "term_filter": lambda p, v: _str(p, v, TERM_FILTERS),
    "tunable": _str_tuple,
}
_STRAT_EXTRA: Mapping[str, Mapping[str, Callable[[str, Any], Any]]] = MappingProxyType(
    {
        "A": {
            "atr_sma_len": _int,
            "oi_lookback": _int,
            "oi_sma_len": _int,
        },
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
    }
)
_TERM_SCHEMA = {"theta_ry": _num, "min_next_volume_ratio": _num}


def _parse_params(name: str, raw: Any, path: str) -> Mapping[str, Mapping[str, Any]]:
    """三档尺度参数表：A–D 必须齐全且只允许三档（设计 §5.3–§5.6）。"""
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


def _parse_strategies(data: Any, universe: UniverseConfig) -> StrategiesConfig:
    root = _table(
        data,
        {**{name: (lambda p, v: v) for name in STRATEGY_NAMES}, "term": lambda p, v: _table(v, _TERM_SCHEMA, p)},
        "strategies",
    )
    names = set(universe.products)
    out: dict[str, StrategyCfg] = {}
    for name in STRATEGY_NAMES:
        path = f"strategies.{name}"
        raw = root[name]
        if name == "E":
            table = _table(raw, {"enabled": _bool}, path)
            out[name] = StrategyCfg(
                name=name,
                enabled=table["enabled"],
                scale=None,
                products=(),
                max_slots=None,
                priority=None,
                allow_open=None,
                term_filter=None,
                tunable=(),
                options=MappingProxyType({}),
                params=MappingProxyType({}),
            )
            continue
        schema = {**_STRAT_COMMON, **_STRAT_EXTRA[name]}
        table = _table(raw, schema, path, optional={"params": lambda p, v: v})
        unknown_products = sorted(set(table["products"]) - names)
        if unknown_products:
            _fail(f"{path}.products", f"品种不在 universe.toml 中：{unknown_products}")
        opts = {key: table[key] for key in _STRAT_EXTRA[name]}
        out[name] = StrategyCfg(
            name=name,
            enabled=table["enabled"],
            scale=table["scale"],
            products=table["products"],
            max_slots=table["max_slots"],
            priority=table["priority"],
            allow_open=table["allow_open"],
            term_filter=table["term_filter"],
            tunable=table["tunable"],
            options=MappingProxyType(opts),
            params=_parse_params(name, table["params"], f"{path}.params"),
        )
    return StrategiesConfig(
        strategies=MappingProxyType(out),
        term=TermCfg(**root["term"]),
    )


# ---------------------------------------------------------------------------
# costs.toml（设计 §7.2）
# ---------------------------------------------------------------------------

_COST_DEFAULT = {
    "slip_entry_ticks": _int,
    "slip_exit_ticks": _int,
    "slip_stop_ticks": _int,
    "slip_session_open_extra": _int,
    "fee_markup": _num,
    "margin_markup": _num,
}
_COST_SCENARIO = {"slip_mult": _num, "fee_mult": _num}
_COST_PRODUCT = {
    "fee_type": lambda p, v: _str(p, v, FEE_TYPES),
    "open_fee": lambda p, v: _num(p, v, allow_nan=True),
    "close_fee": lambda p, v: _num(p, v, allow_nan=True),
    "close_today_fee": lambda p, v: _num(p, v, allow_nan=True),
    "broker_margin_rate": lambda p, v: _num(p, v, allow_nan=True),
}
SCENARIO_NAMES: tuple[str, ...] = ("base", "stress", "extreme")


def _parse_costs(data: Any, universe: UniverseConfig) -> CostsConfig:
    """costs.toml：费率与保证金率允许 nan，其余键不允许（设计 §7.2）。"""
    product_names = set(universe.products)
    if not isinstance(data, dict):
        _fail("costs", f"类型错误，需要表，实际 {type(data).__name__}")
    unknown = sorted(set(data) - {"default", "scenario"} - product_names)
    if unknown:
        _fail("costs", f"未知键 {unknown}")
    for key in ("default", "scenario"):
        if key not in data:
            _fail("costs", f"缺失键 {key!r}")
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
    missing_products = sorted(product_names - set(data))
    if missing_products:
        _fail("costs", f"缺少品种费率表 {missing_products}")
    products = {}
    for name in sorted(product_names):
        table = _table(data[name], _COST_PRODUCT, f"costs.{name}")
        products[name] = CostProductCfg(product=name, **table)
    return CostsConfig(
        default=default,
        scenarios=MappingProxyType(scenarios),
        products=MappingProxyType(products),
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
    if pos.max_products_cap is not None:
        _require(1 <= pos.max_products_cap <= 4, "C3：overlay max_products_cap 必须 1..4")
        _require(
            pos.max_products_cap <= max(caps),
            f"C3：overlay max_products_cap {pos.max_products_cap} 超过档位上限 {max(caps)}",
        )
    _require(risk.margin_target_pct <= 0.45, f"C3：margin_target_pct 不得高于 0.45，实际 {risk.margin_target_pct}")
    _require(risk.margin_hard_pct <= 0.50, f"C3：margin_hard_pct 不得高于 0.50，实际 {risk.margin_hard_pct}")
    _require(risk.margin_target_pct <= risk.margin_hard_pct, "C3：margin_target_pct 不得高于 margin_hard_pct")

    # C4：单手保证金与单笔亏损上限
    _require(risk.per_lot_margin_cap <= 5000, f"C4：per_lot_margin_cap 不得高于 5000，实际 {risk.per_lot_margin_cap}")
    _require(risk.per_trade_cap <= 600, f"C4：per_trade_cap 不得高于 600，实际 {risk.per_trade_cap}")
    _require(risk.per_trade_pct <= 0.02, f"C4：per_trade_pct 不得高于 0.02，实际 {risk.per_trade_pct}")
    _require(
        risk.caution_r_max <= risk.per_trade_cap,
        f"C4：caution_r_max {risk.caution_r_max} 不得高于 per_trade_cap {risk.per_trade_cap}",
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

    # C7：信号周期只允许 1H / H4
    for name, strat in cfg.strategies.strategies.items():
        for scale, params in strat.params.items():
            period = params.get("period")
            if period is not None:
                _require(
                    period in SIGNAL_PERIODS,
                    f"C7：strategies.{name}.params.{scale}.period={period!r} 不属于 {list(SIGNAL_PERIODS)}",
                )

    # 设计附加限制（第 1 号指令二.1）
    _require(risk.heat_pct <= 0.08, f"heat_pct 不得高于 0.08，实际 {risk.heat_pct}")
    _require(risk.caution_heat_pct <= risk.heat_pct, "caution_heat_pct 不得高于 heat_pct")
    lows = [low for low, _ in pos.max_products_tiers]
    _require(
        lows == sorted(lows) and len(set(lows)) == len(lows),
        f"max_products_tiers 的权益下限必须严格递增，实际 {lows}",
    )


def _build(raw: Mapping[str, Any], *, source: str, frozen_dir: str = "", overlays: tuple[str, ...] = ()) -> Config:
    """由已读入的四份 TOML 组装并校验配置。"""
    for key in ("settings", "universe", "strategies", "costs"):
        if key not in raw:
            raise ConfigError(f"缺少配置文件：{key}.toml")
    settings = _parse_settings(raw["settings"])
    universe = _parse_universe(raw["universe"])
    strategies = _parse_strategies(raw["strategies"], universe)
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
    """把一份 overlay 合入原始 dict，逐键校验"只能收紧"（设计 §1.6）。"""
    label = str(path)
    if not isinstance(data, dict):
        _fail(label, f"overlay 必须是表，实际 {type(data).__name__}")
    unknown = sorted(set(data) - {"position", "strategies", "universe"})
    if unknown:
        _fail(label, f"overlay 不允许的段 {unknown}")
    if "position" in data:
        section = data["position"]
        if not isinstance(section, dict):
            _fail(f"{label}.position", "需要表")
        bad = sorted(set(section) - set(_POSITION_OPTIONAL))
        if bad:
            _fail(f"{label}.position", f"overlay 不允许的键 {bad}")
        if "max_products_cap" in section:
            cap = _int(f"{label}.position.max_products_cap", section["max_products_cap"])
            current = cfg.settings.position.max_products_cap
            tiers_max = max(t[1] for t in cfg.settings.position.max_products_tiers)
            ceiling = tiers_max if current is None else min(current, tiers_max)
            if cap < 1 or cap > 4:
                _fail(f"{label}.position.max_products_cap", "取值必须在 1..4（C3）")
            if cap > ceiling:
                _fail(f"{label}.position.max_products_cap", f"overlay 只能收紧：{cap} > 当前上限 {ceiling}")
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
                    if not isinstance(value, bool):
                        _fail(f"{label}.strategies.{name}.allow_open", "需要布尔值")
                    if value:
                        _fail(f"{label}.strategies.{name}.allow_open", "overlay 只能把 allow_open 由 true 改为 false")
                    if base.allow_open is None:
                        _fail(f"{label}.strategies.{name}.allow_open", f"策略 {name} 没有 allow_open 键")
                    raw["strategies"][name]["allow_open"] = False
                elif key == "max_scale":
                    scale = _str(f"{label}.strategies.{name}.max_scale", value, SCALES)
                    current_scale = base.scale
                    if current_scale is None:
                        _fail(f"{label}.strategies.{name}.max_scale", f"策略 {name} 没有尺度参数")
                    if SCALE_RANK[scale] > SCALE_RANK[current_scale]:
                        _fail(
                            f"{label}.strategies.{name}.max_scale",
                            f"overlay 只能向保守移动：{scale} 比当前 {current_scale} 更激进",
                        )
                    raw["strategies"][name]["scale"] = scale
                else:
                    _fail(f"{label}.strategies.{name}", f"overlay 不允许的键 {key!r}")
    if "universe" in data:
        section = data["universe"]
        if not isinstance(section, dict):
            _fail(f"{label}.universe", "需要表")
        bad = sorted(set(section) - {"disable_products"})
        if bad:
            _fail(f"{label}.universe", f"overlay 不允许的键 {bad}")
        if "disable_products" in section:
            names = _str_tuple(f"{label}.universe.disable_products", section["disable_products"])
            unknown_names = sorted(set(names) - set(cfg.universe.products))
            if unknown_names:
                _fail(f"{label}.universe.disable_products", f"未知品种 {unknown_names}")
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










