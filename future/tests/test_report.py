"""cta/report.py 的离线测试：日报与周报的信息口径（设计 §6.4）。"""

from __future__ import annotations

import pytest

from cta.report import (
    DailyInputs,
    Health,
    PositionLine,
    TradeLine,
    build_daily_report,
    build_weekly_report,
)


def sample_day(day: int, *, pnl: float = 100.0, dd: float = 0.02) -> DailyInputs:
    return DailyInputs(
        trading_day=day,
        balance=31000.0,
        nav=1.0333,
        peak_nav=1.05,
        drawdown=dd,
        day_pnl=pnl,
        risk_state="NORMAL",
        positions=[
            PositionLine(
                product="rb",
                strategy="A",
                direction=1,
                scale="normal",
                entry_price=4000.0,
                stop=3900.0,
                phase="INITIAL",
                r_multiple=0.75,
            )
        ],
        trades=[
            TradeLine(
                product="rb",
                symbol="SHFE.rb2601",
                offset="OPEN",
                direction=1,
                price=4001.0,
                volume=1,
                slippage_ticks=1.0,
            )
        ],
        rejected_signals=3,
        entered=["m"],
        exited=["MA"],
        health=Health(disconnects=1, max_latency_ms=250.0, memory_mb=512.0),
    )


def test_daily_report_contains_all_sections() -> None:
    """设计 §6.4：权益、净值、回撤、当日盈亏、持仓明细、成交、被拒信号、入池变化、系统健康。"""
    text = build_daily_report(sample_day(20261204))
    assert text.splitlines()[0] == "日报 20261204"
    assert "权益 31000.00 元" in text
    assert "净值 1.0333" in text
    assert "回撤 0.0200" in text
    assert "当日盈亏 100.00 元" in text
    assert "持仓 1 个品种" in text
    assert "- rb A 多 normal" in text
    assert "成本 4000.00" in text and "止损 3900.00" in text
    assert "阶段 INITIAL" in text and "浮动 0.7500R" in text
    assert "当日成交 1 笔" in text
    assert "SHFE.rb2601 OPEN 多" in text and "滑点 1.0 跳" in text
    assert "被拒信号 3 个" in text
    assert "入池 m" in text and "出池 MA" in text
    assert "断线 1 次" in text and "最大延迟 250 ms" in text and "内存 512 MB" in text


def test_daily_report_without_positions_or_trades() -> None:
    """空仓与无成交日必须显式写明，不能留下空白栏。"""
    day = DailyInputs(
        trading_day=20261205,
        balance=30000.0,
        nav=1.0,
        peak_nav=1.0,
        drawdown=0.0,
        day_pnl=0.0,
        risk_state="NORMAL",
    )
    text = build_daily_report(day)
    assert "持仓 0 个品种：无持仓" in text
    assert "当日成交 0 笔：无成交" in text
    assert "交易池变化：入池 无｜出池 无" in text


def test_weekly_report_aggregates_days() -> None:
    """周报：区间、周盈亏合计、周内最大回撤、成交与被拒信号合计。"""
    days = [
        sample_day(20261201, pnl=100.0, dd=0.01),
        sample_day(20261202, pnl=-40.0, dd=0.08),
        sample_day(20261203, pnl=10.0, dd=0.03),
    ]
    text = build_weekly_report(days)
    lines = text.splitlines()
    assert lines[0] == "周报 20261201–20261203（3 个交易日）"
    assert "周盈亏 70.00 元" in text
    assert "周内最大回撤 0.0800" in text
    assert "成交 3 笔｜被拒信号 9 个" in text
    assert "期末持仓 1 个品种" in text
    assert "入池 m" in text and "出池 MA" in text


def test_weekly_report_requires_days() -> None:
    with pytest.raises(ValueError):
        build_weekly_report([])
