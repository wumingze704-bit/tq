"""全局数据结构：Bar、Signal、OrderIntent、Fill、PositionState、RollEvent、RollPlan、SyncReport。

设计 §2.6 核心数据结构。价格口径（设计 §3.5 第 7 条）：Bar 在复权序列中为复权价，在具体合约序列中为
真实价格；Signal.ref_price/stop_price 为复权价；Fill、OrderIntent、PositionState 的价格一律为所交易
具体合约的真实价格。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Bar:
    """单根已结算 K 线（设计 §2.6）。"""

    product: str
    period: str                   # "1h" | "h4" | "1d"
    datetime: int                 # K 线起点，北京时间纳秒
    trading_day: int              # YYYYMMDD
    open: float
    high: float
    low: float
    close: float
    volume: int
    open_oi: int
    close_oi: int
    contract: str                 # 该 K 线所属具体合约（复权序列与具体合约序列均填写）


@dataclass(frozen=True)
class Signal:
    """策略信号（设计 §2.6、§5.1）。ENTRY 的 stop_price/stop_dist 必填。"""

    signal_id: str                # f"{strategy}:{product}:{bar_datetime}:{direction}:{kind}"
    strategy: str
    scale: str
    product: str
    period: str                   # 信号周期 "1h" | "h4"
    kind: str                     # ENTRY | EXIT
    direction: int                # +1 多 / -1 空（EXIT 为被平持仓的方向）
    bar_datetime: int
    ref_price: float              # 信号 K 线收盘价（复权）
    atr: float                    # 风险标尺 ATR(risk_period,20)，复权序列
    risk_period: str              # "1h" | "h4"，取自策略配置
    stop_price: float | None      # ENTRY 必填（复权）
    stop_dist: float | None       # ENTRY 必填：d_sig = |ref_price − stop_price|，已按 §4.6 约束
    ladder_step: float | None     # 仅 G：阶梯步长（价格距离）= step × atr；其他策略为 None
    score: float                  # 0~1，用于同批排序
    reason: str


@dataclass
class OrderIntent:
    """待执行的委托意图（设计 §2.6、§4.5）。symbol 必须是具体合约。"""

    intent_id: str                # = signal_id；换月为 f"ROLL:{product}:{trading_day}"
    product: str
    symbol: str                   # 具体合约，禁止 KQ.m@/KQ.i@
    action: str                   # OPEN | CLOSE | ROLL
    direction: int
    ref_price: float              # 真实价格 = 信号 ref_price − adj（当前段 adj = 0；换月边界按 04 §6.1 换算）
    stop_dist: float              # OPEN 必填
    strategy: str                 # 发出信号的策略；ROLL 为持仓所属策略
    scale: str
    risk_period: str              # "1h" | "h4"
    risk_atr: float               # 信号时的 ATR(risk_period,20)，供 §4.5 与建仓使用
    ladder_step: float | None     # 取自 Signal.ladder_step
    reason: str


@dataclass(frozen=True)
class Fill:
    """成交回报（设计 §2.6、§6.1）。"""

    order_id: str
    intent_id: str
    symbol: str
    direction: int
    offset: str                   # OPEN | CLOSE | CLOSETODAY
    price: float
    volume: int
    commission: float
    trade_time: int               # ns
    trading_day: int


@dataclass
class PositionState:
    """持仓状态与止损状态机字段（设计 §2.6、§4.6、§6.2）。"""

    product: str                  # "FG"
    symbol: str                   # "CZCE.FG509"
    strategy: str                 # "A"
    scale: str                    # "normal"
    direction: int                # +1 多 / -1 空
    volume: int                   # 恒为 1
    entry_price: float
    entry_time: int               # ns
    entry_trading_day: int
    entry_atr: float              # 入场时风险标尺 ATR(risk_period,20)
    initial_stop: float
    stop: float
    risk_period: str              # "1h" | "h4"，开仓时确定，持仓期间不变
    ladder_step: float | None     # 阶梯步长（价格距离），开仓时由 OrderIntent 写入，仅 G；其他为 None
    ladder_stop: float | None     # 当前阶梯止损（02 §4.6 由 StopManager 计算），未生效为 None
    r_price: float                # 1R 价格距离 = stop_dist
    r_money: float                # 1R 金额
    mfe_price: float              # 持仓以来最有利价格（多头即 HH，空头即 LL；持仓合约真实价格）
    mae_price: float              # 持仓以来最不利价格
    bars_held: int                # 已结算且有成交的 1H 根数
    phase: str                    # PENDING_ENTRY | INITIAL | BREAKEVEN | TRAILING | ROLLING | PENDING_EXIT | CLOSED
    phase_before_roll: str        # ROLLING 期间记录原阶段，否则为 ""
    signal_id: str
    order_ids: list[str] = field(default_factory=list)
    roll_count: int = 0
    exit_reason: str = ""         # STOP | BREAKEVEN | TRAIL | TIME | STRATEGY | HOLIDAY | GUARD | ROLL_ABORT | SIM_RESET | ""


@dataclass(frozen=True)
class RollEvent:
    """信号序列换月事件（设计 §3.5，换月表口径）。"""

    product: str
    trading_day: int
    old: str
    new: str
    gap: float


@dataclass(frozen=True)
class RollPlan:
    """持仓换月计划（设计 §6.2），回测与实盘由同一函数生成。"""

    product: str
    decided_day: int
    execute_day: int
    old: str
    new: str
    forced: bool


@dataclass(frozen=True)
class SyncReport:
    """单序列增量同步结果（设计 §3.4）。"""

    symbol: str
    period: str
    rows: int
    first: int
    last: int
    dropped_nan: int
    overlap_diff: int
    gaps: list[tuple[int, int]]
    ok: bool
    error: str | None

