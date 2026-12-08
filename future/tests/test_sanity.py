"""健全性报告 sanity.json（设计 §7.3 S1~S8）。"""

from __future__ import annotations

from backtest.sanity import FAIL, PASS, WARN, evaluate_run, expected_trades_from_text

DAYS = [20260101 + index for index in range(120)]


def payload(**overrides) -> dict:
    """默认全部正常的一次运行（120 个交易日、1 折、存在交易与影子交易）。"""
    base = {
        "data_end": DAYS[-1],
        "trades": [{"entry_trading_day": DAYS[50], "pnl": 100.0}],
        "equity_daily": [
            {"trading_day": day, "nav": 1.0, "guard_state": "NORMAL", "paused": [], "active": 5}
            for day in DAYS
        ],
        "stats": {
            "coverage": {"c": {"max_invalid_run": 3, "first": DAYS[0], "last": DAYS[-1]}},
            "funnel": [
                {"day": DAYS[20], "strategy": "A", "counts": {"TRIGGERED": 2}},
                {"day": DAYS[90], "strategy": "A", "counts": {"TRIGGERED": 3}},
            ],
            "shadow_trades": [{"entry_trading_day": DAYS[60], "r_multiple": 0.5}],
            "reject_reasons": {"REJECT_RISK:PER_LOT_MARGIN": 3, "REJECT_RISK:HEAT": 4},
            "max_data_day": DAYS[-1],
        },
        "fold_ranges": [{"index": 0, "start": DAYS[0], "end": DAYS[-1]}],
        "trading_days": DAYS,
        "expected_trades": 1,
        "fold_cache": [{"file": "fold_0.json", "cache_key": "abc", "expected": "abc"}],
    }
    base.update(overrides)
    return base


def test_normal_run_passes() -> None:
    result = evaluate_run(**payload())
    assert result["verdict"] == PASS, result["items"]


def test_s1_coverage_gap_fails() -> None:
    body = payload()
    body["stats"]["coverage"] = {"c": {"max_invalid_run": 20}}
    result = evaluate_run(**body)
    assert result["verdict"] == FAIL
    assert result["items"]["S1"]["status"] == FAIL


def test_s2_triggered_half_missing_fails() -> None:
    body = payload()
    body["stats"]["funnel"] = [
        {"day": DAYS[80], "strategy": "A", "counts": {"TRIGGERED": 12}},
    ]
    result = evaluate_run(**body)
    assert result["verdict"] == FAIL
    assert result["items"]["S2"]["status"] == FAIL


def test_s3_first_signal_too_late_fails() -> None:
    body = payload()
    body["stats"]["funnel"] = [
        {"day": DAYS[100], "strategy": "A", "counts": {"TRIGGERED": 12}},
    ]
    result = evaluate_run(**body)
    assert result["items"]["S3"]["status"] == FAIL


def test_s3_uses_active_count_in_first_window() -> None:
    """D-34 回归：S3 的「同期 ACTIVE」只看起点起 40 个交易日窗口（设计 §7.3 S3）。"""
    body = payload()
    body["stats"]["funnel"] = [
        {"day": DAYS[100], "strategy": "A", "counts": {"TRIGGERED": 12}},
    ]
    # 起点后 40 个交易日内池子尚未建立（ACTIVE = 0），之后才 ≥ 3：不算冷启动缺陷
    body["equity_daily"] = [
        {"trading_day": day, "nav": 1.0, "guard_state": "NORMAL", "paused": [], "active": (0 if index < 50 else 45)}
        for index, day in enumerate(DAYS)
    ]
    result = evaluate_run(**body)
    assert result["items"]["S3"]["status"] == PASS, result["items"]["S3"]

    # 窗口内已有 5 个 ACTIVE，仍长时间无信号 → 判 FAIL
    body["equity_daily"] = [
        {"trading_day": day, "nav": 1.0, "guard_state": "NORMAL", "paused": [], "active": (5 if index < 50 else 45)}
        for index, day in enumerate(DAYS)
    ]
    result = evaluate_run(**body)
    assert result["items"]["S3"]["status"] == FAIL


def _three_fold_payload(funnel: list[dict]) -> dict:
    """三段折的载荷（D-69：逐折首笔距离只是报告指标，样本外起点才是冷启动点）。"""
    body = payload()
    body["stats"]["funnel"] = funnel
    body["fold_ranges"] = [
        {"index": 0, "start": DAYS[0], "end": DAYS[9]},
        {"index": 1, "start": DAYS[10], "end": DAYS[29]},
        {"index": 2, "start": DAYS[30], "end": DAYS[119]},
    ]
    body["equity_daily"] = [
        {"trading_day": day, "nav": 1.0, "guard_state": "NORMAL", "paused": [], "active": 26} for day in DAYS
    ]
    return body


def test_s3_late_first_signal_in_later_fold_passes() -> None:
    """D-69 回归：样本外连续运行时，后面某一折的稀疏信号区间不判 FAIL（设计 §7.3 S3）。"""
    body = _three_fold_payload(
        [
            {"day": DAYS[1], "strategy": "A", "counts": {"TRIGGERED": 30}},
            {"day": DAYS[12], "strategy": "A", "counts": {"TRIGGERED": 3}},
            {"day": DAYS[79], "strategy": "A", "counts": {"TRIGGERED": 7}},
        ]
    )
    result = evaluate_run(**body)
    assert result["items"]["S3"]["status"] == PASS, result["items"]["S3"]
    assert "折2:+49日" in result["items"]["S3"]["detail"]


def test_s3_late_first_signal_at_run_start_fails() -> None:
    """样本外起点才是冷启动点：首笔信号距 trade_start > 40 个交易日且池子已建立 → FAIL。"""
    body = payload()
    body["stats"]["funnel"] = [
        {"day": DAYS[45], "strategy": "A", "counts": {"TRIGGERED": 30}},
        {"day": DAYS[90], "strategy": "A", "counts": {"TRIGGERED": 10}},
    ]
    result = evaluate_run(**body)
    assert result["items"]["S3"]["status"] == FAIL


def test_s3_run_start_uses_first_equity_day_not_research_window() -> None:
    """D-70：run 级 S3 从实际样本外起点（首条净值日）起算，忽略更早的样本内漏斗。

    run.py 的 WF 传研究窗口（含样本内）作为 `trading_days`，漏斗也记录 `trade_start` 之前的
    GATED/TRIGGERED；若用 `trading_days[0]` 作起点，会把样本内信号当成样本外首信号，使
    40 个交易日的冷启动检查永远通过。设计 §7.3 S3 要求距 `trade_start`。
    """
    pre = [20180102 + index for index in range(5)]
    oos = [20200102 + index for index in range(120)]
    body = payload()
    body["trading_days"] = pre + oos
    body["equity_daily"] = [
        {"trading_day": day, "nav": 1.0, "guard_state": "NORMAL", "paused": [], "active": 5}
        for day in oos
    ]
    body["fold_ranges"] = [{"index": 0, "start": oos[0], "end": oos[-1]}]
    body["stats"]["funnel"] = [
        {"day": pre[1], "strategy": "A", "counts": {"TRIGGERED": 5}},  # 样本内信号
        {"day": oos[45], "strategy": "A", "counts": {"TRIGGERED": 5}},  # 样本外首信号 +45
    ]
    result = evaluate_run(**body)
    assert result["items"]["S3"]["status"] == FAIL, result["items"]["S3"]
    assert "45" in result["items"]["S3"]["detail"]


def test_s3_empty_fold_while_others_normal_fails() -> None:
    """某折整折无 TRIGGERED 而其他折正常 → 数据/状态缺陷特征（§7.4 第 11 条）。"""
    body = _three_fold_payload(
        [
            {"day": DAYS[1], "strategy": "A", "counts": {"TRIGGERED": 30}},
            {"day": DAYS[45], "strategy": "A", "counts": {"TRIGGERED": 0}},
            {"day": DAYS[85], "strategy": "A", "counts": {"TRIGGERED": 12}},
        ]
    )
    result = evaluate_run(**body)
    assert result["items"]["S3"]["status"] == FAIL
    assert "折1:整折无 TRIGGERED" in result["items"]["S3"]["detail"]


def test_s3_empty_fold_without_pool_passes() -> None:
    """整折无信号但该折窗口内池子未建立 → 不计为缺陷。"""
    body = _three_fold_payload(
        [
            {"day": DAYS[1], "strategy": "A", "counts": {"TRIGGERED": 30}},
            {"day": DAYS[85], "strategy": "A", "counts": {"TRIGGERED": 12}},
        ]
    )
    body["equity_daily"] = [
        {
            "trading_day": day,
            "nav": 1.0,
            "guard_state": "NORMAL",
            "paused": [],
            "active": (0 if 10 <= index <= 50 else 26),
        }
        for index, day in enumerate(DAYS)
    ]
    body["stats"]["funnel"] = [
        {"day": DAYS[1], "strategy": "A", "counts": {"TRIGGERED": 30}},
        {"day": DAYS[85], "strategy": "A", "counts": {"TRIGGERED": 12}},
    ]
    result = evaluate_run(**body)
    assert result["items"]["S3"]["status"] == PASS, result["items"]["S3"]


def test_s4_stagnation_without_shadow_fails() -> None:
    body = payload()
    body["equity_daily"] = [
        {
            "trading_day": day,
            "nav": 0.9,
            "guard_state": ("HALT_NEW" if 10 <= index <= 90 else "NORMAL"),
            "paused": [],
            "active": 5,
        }
        for index, day in enumerate(DAYS)
    ]
    body["stats"]["shadow_trades"] = []
    result = evaluate_run(**body)
    assert result["items"]["S4"]["status"] == FAIL


def test_s4_stagnation_with_shadow_passes() -> None:
    body = payload()
    body["equity_daily"] = [
        {
            "trading_day": day,
            "nav": 0.9,
            "guard_state": ("HALT_NEW" if 10 <= index <= 90 else "NORMAL"),
            "paused": [],
            "active": 5,
        }
        for index, day in enumerate(DAYS)
    ]
    body["stats"]["shadow_trades"] = [{"entry_trading_day": DAYS[40], "r_multiple": 0.2}]
    result = evaluate_run(**body)
    assert result["items"]["S4"]["status"] == PASS


def test_s5_reject_concentration_warns() -> None:
    body = payload()
    body["stats"]["reject_reasons"] = {"REJECT_RISK:HEAT": 19, "REJECT_RISK:UNIVERSE:WATCH": 1}
    result = evaluate_run(**body)
    assert result["verdict"] == WARN
    assert result["items"]["S5"]["status"] == WARN


def test_s6_reads_beyond_data_end_fails() -> None:
    body = payload()
    body["stats"]["max_data_day"] = DAYS[-1] + 1
    result = evaluate_run(**body)
    assert result["items"]["S6"]["status"] == FAIL


def test_s7_stale_fold_cache_fails() -> None:
    body = payload()
    body["fold_cache"] = [{"file": "fold_0.json", "cache_key": "old", "expected": "new"}]
    result = evaluate_run(**body)
    assert result["items"]["S7"]["status"] == FAIL


def test_s8_low_ratio_warns_and_skip_without_prereg() -> None:
    body = payload()
    body["expected_trades"] = 100  # 实际 1 笔
    result = evaluate_run(**body)
    assert result["items"]["S8"]["status"] == WARN
    assert result["verdict"] == WARN

    body = payload()
    body["expected_trades"] = None
    result = evaluate_run(**body)
    assert result["items"]["S8"]["status"] == PASS
    assert result["verdict"] == PASS


def test_expected_trades_from_prereg_text() -> None:
    assert expected_trades_from_text("预期笔数：137\n") == 137
    assert expected_trades_from_text("预期笔数: 42") == 42
    assert expected_trades_from_text("没有这一行") is None
