"""日报与周报：权益、净值、回撤、持仓、成交、被拒信号与系统健康（设计 §6.4 日报内容）。

本模块纯逻辑（不导入 tqsdk）：由 `cta.app` 在 15:30（日盘）与夜盘收盘 +15 分钟的任务中调用，
生成文本交给 `cta.alert.Alerter.send(level="INFO")`。
日报口径与设计 §6.4 一致：权益、净值、回撤、当日盈亏、持仓明细（品种、策略、方向、成本、止损、阶段、浮动 R）、
当日成交、被拒信号数、交易池变化、系统健康（断线次数、最大延迟、内存）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


def _money(value: float) -> str:
    """金额保留两位小数。"""
    return f"{float(value):.2f}"


def _ratio(value: float) -> str:
    """比率（净值、回撤、浮动 R）保留四位小数。"""
    return f"{float(value):.4f}"


def _side(direction: int) -> str:
    """方向中文（+1 多 / -1 空）。"""
    return "多" if int(direction) > 0 else "空"


@dataclass(frozen=True)
class PositionLine:
    """持仓明细的一行（字段来自 `PositionState`，设计 §2.6、§6.4）。"""

    product: str
    strategy: str
    direction: int
    scale: str
    entry_price: float
    stop: float
    phase: str
    r_multiple: float


@dataclass(frozen=True)
class TradeLine:
    """当日成交的一行（字段来自 `Fill` 与滑点归因，设计 §6.1、§6.4）。"""

    product: str
    symbol: str
    offset: str
    direction: int
    price: float
    volume: int
    slippage_ticks: float = 0.0


@dataclass(frozen=True)
class Health:
    """系统健康（设计 §6.4 日报的"系统健康"一栏）。"""

    disconnects: int = 0
    max_latency_ms: float = 0.0
    memory_mb: float = 0.0


@dataclass(frozen=True)
class DailyInputs:
    """单个交易日的日报输入（权益口径见设计 §4.7：净值单位与峰值净值）。"""

    trading_day: int
    balance: float
    nav: float
    peak_nav: float
    drawdown: float
    day_pnl: float
    risk_state: str
    positions: Sequence[PositionLine] = ()
    trades: Sequence[TradeLine] = ()
    rejected_signals: int = 0
    entered: Sequence[str] = ()
    exited: Sequence[str] = ()
    health: Health = Health()


def build_daily_report(data: DailyInputs) -> str:
    """生成日报文本（设计 §6.4：15:30 与夜盘收盘 +15 分钟各一次）。"""
    lines: list[str] = [
        f"日报 {int(data.trading_day)}",
        f"权益 {_money(data.balance)} 元｜净值 {_ratio(data.nav)}｜峰值净值 {_ratio(data.peak_nav)}"
        f"｜回撤 {_ratio(data.drawdown)}｜当日盈亏 {_money(data.day_pnl)} 元｜风控状态 {data.risk_state}",
    ]
    if data.positions:
        lines.append(f"持仓 {len(data.positions)} 个品种：")
        for item in data.positions:
            lines.append(
                f"- {item.product} {item.strategy} {_side(item.direction)} {item.scale}"
                f"｜成本 {_money(item.entry_price)}｜止损 {_money(item.stop)}"
                f"｜阶段 {item.phase}｜浮动 {_ratio(item.r_multiple)}R"
            )
    else:
        lines.append("持仓 0 个品种：无持仓")
    if data.trades:
        lines.append(f"当日成交 {len(data.trades)} 笔：")
        for trade in data.trades:
            lines.append(
                f"- {trade.product} {trade.symbol} {trade.offset} {_side(trade.direction)}"
                f"｜价格 {_money(trade.price)}｜{int(trade.volume)} 手｜滑点 {float(trade.slippage_ticks):.1f} 跳"
            )
    else:
        lines.append("当日成交 0 笔：无成交")
    lines.append(f"被拒信号 {int(data.rejected_signals)} 个")
    entered = "、".join(data.entered) if data.entered else "无"
    exited = "、".join(data.exited) if data.exited else "无"
    lines.append(f"交易池变化：入池 {entered}｜出池 {exited}")
    lines.append(
        f"系统健康：断线 {int(data.health.disconnects)} 次"
        f"｜最大延迟 {float(data.health.max_latency_ms):.0f} ms"
        f"｜内存 {float(data.health.memory_mb):.0f} MB"
    )
    return "\n".join(lines)


def build_weekly_report(days: Sequence[DailyInputs]) -> str:
    """生成周报文本（设计 §6.4：周报与日报同一信息口径）。"""
    if not days:
        raise ValueError("周报至少需要一个交易日的数据")
    ordered = list(days)
    first, last = int(ordered[0].trading_day), int(ordered[-1].trading_day)
    pnl = sum(float(item.day_pnl) for item in ordered)
    trades = sum(len(item.trades) for item in ordered)
    rejected = sum(int(item.rejected_signals) for item in ordered)
    max_dd = max(float(item.drawdown) for item in ordered)
    entered: list[str] = []
    exited: list[str] = []
    for item in ordered:
        entered.extend(item.entered)
        exited.extend(item.exited)
    final = ordered[-1]
    lines: list[str] = [
        f"周报 {first}–{last}（{len(ordered)} 个交易日）",
        f"期末权益 {_money(final.balance)} 元｜净值 {_ratio(final.nav)}｜峰值净值 {_ratio(final.peak_nav)}"
        f"｜周内最大回撤 {_ratio(max_dd)}｜周盈亏 {_money(pnl)} 元｜风控状态 {final.risk_state}",
        f"期末持仓 {len(final.positions)} 个品种｜成交 {trades} 笔｜被拒信号 {rejected} 个",
        f"交易池变化：入池 {'、'.join(dict.fromkeys(entered)) or '无'}｜出池 {'、'.join(dict.fromkeys(exited)) or '无'}",
        f"系统健康（最后一日）：断线 {int(final.health.disconnects)} 次"
        f"｜最大延迟 {float(final.health.max_latency_ms):.0f} ms"
        f"｜内存 {float(final.health.memory_mb):.0f} MB",
    ]
    return "\n".join(lines)

