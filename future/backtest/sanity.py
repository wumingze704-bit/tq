"""运行健全性报告 sanity.json（设计 §7.3 S1~S8）。

每次回测运行都必须调用 `evaluate_run` 并写出 `sanity.json`：`verdict` 为
`PASS | WARN | FAIL`，`items` 给出每项明细。判定 `FAIL` 的运行无效，按缺陷处理，
不得据此判定策略 failed / passed（设计 §7.3、§7.4 第 11 条、规则页 Q3）。

本模块只做统计判定，不读取数据、不联网、不写文件；输入来自 `BacktestEngine`
的 `stats` 与 `run.py` 汇总的运行信息。
"""

from __future__ import annotations

import math
from typing import Mapping, Sequence

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"

#: S1：连续「有数据但指标无效」的交易日数达到该值即 FAIL（设计 §7.3）。
INVALID_RUN_LIMIT = 20
#: S2：一折的一侧 TRIGGERED 为 0、另一侧不少于该值即 FAIL（冷启动或边界缺陷特征）。
TRIGGERED_SPLIT_LIMIT = 10
#: S3：样本外首笔 TRIGGERED 距 trade_start 超过该交易日数（且同期 ACTIVE 品种 ≥ 3）即 FAIL；
#: 逐折首笔信号距离作为报告指标（设计 §7.3 S3，§7.1 折边界不重置状态，逐折不存在冷启动）。
FIRST_SIGNAL_LIMIT = 40
ACTIVE_MIN = 3
#: S4：非 NORMAL 状态连续停留超过该交易日数且影子账本无交易即 FAIL。
STAGNATION_LIMIT = 60
#: S5：单一拒绝原因占比超过该值 → WARN。
REJECT_CONCENTRATION = 0.8
#: S8：实际笔数 / 预期笔数低于该值 → WARN（须先做漏斗诊断）。
EXPECTED_RATIO_WARN = 0.6


def _trading_index(trading_days: Sequence[int]) -> dict[int, int]:
    return {int(day): index for index, day in enumerate(sorted({int(day) for day in trading_days}))}


def _half_counts(funnel: Sequence[Mapping[str, object]], start: int, end: int, index: Mapping[int, int]) -> dict[str, tuple[int, int]]:
    """每策略在折内前半段 / 后半段的 TRIGGERED 笔数（设计 §7.3 S2）。"""
    out: dict[str, list[int]] = {}
    first, last = index.get(int(start), 0), index.get(int(end), 0)
    middle = (first + last) // 2
    for item in funnel:
        day = int(item.get("day", 0))
        if not (int(start) <= day <= int(end)):
            continue
        counts = item.get("counts") or {}
        triggered = int(counts.get("TRIGGERED", 0))  # type: ignore[union-attr]
        name = str(item.get("strategy", ""))
        bucket = out.setdefault(name, [0, 0])
        if index.get(day, 0) <= middle:
            bucket[0] += triggered
        else:
            bucket[1] += triggered
    return {name: (value[0], value[1]) for name, value in out.items()}


def _first_trigger_index(funnel: Sequence[Mapping[str, object]], strategy: str | None, start: int, end: int, index: Mapping[int, int]) -> int | None:
    days = [
        int(item.get("day", 0))
        for item in funnel
        if int(start) <= int(item.get("day", 0)) <= int(end)
        and int((item.get("counts") or {}).get("TRIGGERED", 0)) > 0  # type: ignore[union-attr]
        and (strategy is None or str(item.get("strategy", "")) == str(strategy))
    ]
    if not days:
        return None
    first = index.get(min(days))
    base = index.get(int(start))
    return None if first is None or base is None else first - base


def _active_max_in_window(
    equity_daily: Sequence[Mapping[str, object]],
    index: Mapping[int, int],
    begin: int,
    limit: int,
) -> int:
    """`begin` 起 `limit` 个交易日窗口内 ACTIVE 品种数的最大值（设计 §7.3 S3「同期」）。"""
    base = index.get(int(begin))
    if base is None:
        return 0
    window_end = base + int(limit)
    out = 0
    for row in equity_daily:
        day = int(row.get("trading_day", 0))
        if day < int(begin):
            continue
        position = index.get(day)
        if position is None or position > window_end:
            continue
        out = max(out, int(row.get("active", 0) or 0))
    return out


def _triggered_total(funnel: Sequence[Mapping[str, object]], start: int, end: int) -> int:
    """区间内全策略 TRIGGERED 合计（设计 §7.3 S3「整折无信号」判定）。"""
    return sum(
        int((item.get("counts") or {}).get("TRIGGERED", 0))  # type: ignore[union-attr]
        for item in funnel
        if int(start) <= int(item.get("day", 0)) <= int(end)
    )


def _longest_state_run(rows: Sequence[Mapping[str, object]], key: str) -> tuple[int, int, int]:
    """非 NORMAL / 暂停状态的最长连续交易日数与其起止交易日（设计 §7.3 S4）。"""
    worst, current = 0, 0
    begin = 0
    best_begin, best_end = 0, 0
    for row in rows:
        day = int(row.get("trading_day", 0))
        active = str(row.get(key, "NORMAL")) not in {"NORMAL", ""}
        if active:
            if current == 0:
                begin = day
            current += 1
            if current > worst:
                worst = current
                best_begin, best_end = begin, day
        else:
            current = 0
    return worst, int(best_begin), int(best_end)


def _shadow_trades_between(shadow: Sequence[Mapping[str, object]], begin: int, end: int) -> int:
    if not begin or not end:
        return 0
    return sum(
        1
        for item in shadow
        if int(begin) <= int(item.get("entry_trading_day", 0)) <= int(end)
    )


def evaluate_run(
    *,
    data_end: int,
    trades: Sequence[Mapping[str, object]],
    equity_daily: Sequence[Mapping[str, object]],
    stats: Mapping[str, object] | None = None,
    fold_ranges: Sequence[Mapping[str, object]] | None = None,
    trading_days: Sequence[int] | None = None,
    expected_trades: int | None = None,
    fold_cache: Sequence[Mapping[str, object]] | None = None,
) -> dict:
    """生成 `sanity.json` 结构（设计 §7.3）：`verdict` 与逐项 `items`。"""
    stats = dict(stats or {})
    folds = [dict(item) for item in (fold_ranges or [])]
    days = sorted({int(day) for day in (trading_days or [])})
    if not days:
        days = sorted(
            {
                int(row.get("trading_day", 0))
                for row in list(equity_daily) + list(trades)  # type: ignore[arg-type]
            }
            - {0}
        )
    index = _trading_index(days)
    if not folds and days:
        folds = [{"index": 0, "start": days[0], "end": days[-1]}]
    funnel = list(stats.get("funnel") or [])
    shadow = list(stats.get("shadow_trades") or [])
    items: dict[str, dict] = {}
    verdict = PASS

    def fail(code: str, detail: str) -> None:
        nonlocal verdict
        items[code] = {"status": FAIL, "detail": detail}
        verdict = FAIL

    def warn(code: str, detail: str) -> None:
        nonlocal verdict
        items[code] = {"status": WARN, "detail": detail}
        if verdict == PASS:
            verdict = WARN

    def ok(code: str, detail: str) -> None:
        items[code] = {"status": PASS, "detail": detail}

    # S1 覆盖率：可交易品种在可交易区间内连续 ≥ 20 个交易日「有数据但指标无效」。
    coverage = dict(stats.get("coverage") or {})
    bad = [
        f"{name}:{int(info.get('max_invalid_run', 0))}"
        for name, info in sorted(coverage.items())
        if int(info.get("max_invalid_run", 0)) >= INVALID_RUN_LIMIT
    ]
    if bad:
        fail("S1", "指标无效连续交易日达到上限：" + "，".join(bad))
    else:
        ok("S1", f"覆盖率正常（{len(coverage)} 个品种，最长无效连续交易日 < {INVALID_RUN_LIMIT}）")

    # S2 信号漏斗：折内前半 / 后半的 TRIGGERED 对照。
    s2: list[str] = []
    for fold in folds:
        halves = _half_counts(funnel, int(fold["start"]), int(fold["end"]), index)
        for name, (first, second) in sorted(halves.items()):
            if (first == 0 and second >= TRIGGERED_SPLIT_LIMIT) or (second == 0 and first >= TRIGGERED_SPLIT_LIMIT):
                s2.append(f"折{fold.get('index')}/{name}:{first}/{second}")
    if s2:
        fail("S2", "折内 TRIGGERED 前后半段异常：" + "，".join(s2[:6]))
    else:
        ok("S2", "各折前半 / 后半 TRIGGERED 未出现单侧为 0 而另一侧 ≥ 10")

    # S3 交易时间分布（设计 §7.3 S3）。样本外整段连续运行、折边界只切换尺度（§7.1、§5.14），
    # 因此唯一的冷启动点是 trade_start：FAIL 判定看样本外首笔 TRIGGERED 与 trade_start 的距离；
    # 逐折首笔信号距离只作报告指标。另：某折整折无 TRIGGERED 而其他折正常（≥ TRIGGERED_SPLIT_LIMIT），
    # 且该折窗口内池子已建立 → 数据或状态缺陷特征（§7.4 第 11 条），同样判 FAIL。
    # 起点取实际样本外首日（引擎只在 trade_start 起记录 equity_daily），不能用 `days[0]`：
    # WF 的 `trading_days` 是研究窗口（含样本内），漏斗也记录 trade_start 之前的 TRIGGERED，
    # 用研究窗口起点会把样本内信号当成样本外首信号（D-70）。设计 §7.3 S3：距 trade_start。
    equity_days = sorted({int(row.get("trading_day", 0)) for row in equity_daily} - {0})
    if equity_days:
        run_start = equity_days[0]
        run_end = days[-1] if days else equity_days[-1]
    else:
        run_start, run_end = (days[0], days[-1]) if days else (0, 0)
    run_distance = _first_trigger_index(funnel, None, run_start, run_end, index) if days else None
    run_active = _active_max_in_window(equity_daily, index, run_start, FIRST_SIGNAL_LIMIT) if days else 0
    s3: list[str] = []
    if run_active >= ACTIVE_MIN and run_distance is None:
        s3.append(f"样本外无 TRIGGERED/ACTIVE {run_active}")
    elif run_active >= ACTIVE_MIN and run_distance is not None and run_distance > FIRST_SIGNAL_LIMIT:
        s3.append(f"样本外首信号+{run_distance}日/ACTIVE {run_active}")
    per_fold: list[str] = []
    fold_triggered: list[tuple[int, int, int]] = []
    for fold in folds:
        begin, end = int(fold["start"]), int(fold["end"])
        distance = _first_trigger_index(funnel, None, begin, end, index)
        total = _triggered_total(funnel, begin, end)
        active = _active_max_in_window(equity_daily, index, begin, FIRST_SIGNAL_LIMIT)
        fold_triggered.append((int(fold.get("index", 0)), total, active))
        per_fold.append(f"折{fold.get('index')}:{'无' if distance is None else f'+{distance}'}日/ACTIVE {active}")
    others_normal = any(total >= TRIGGERED_SPLIT_LIMIT for _, total, _ in fold_triggered)
    if others_normal:
        for fold_index, total, active in fold_triggered:
            if total == 0 and active >= ACTIVE_MIN:
                s3.append(f"折{fold_index}:整折无 TRIGGERED/ACTIVE {active}")
    fold_detail = "，".join(per_fold[:6])
    if s3:
        fail("S3", "信号时间分布异常：" + "；".join(s3[:6]) + f"（逐折首笔：{fold_detail}）")
    else:
        ok(
            "S3",
            f"样本外首信号距 trade_start {run_distance} 个交易日，逐折首笔：{fold_detail}",
        )

    # S4 状态机停滞：非 NORMAL 状态连续 > 60 交易日且影子账本无交易。
    run, begin, end = _longest_state_run(equity_daily, "guard_state")
    paused_rows = [
        {"trading_day": row.get("trading_day"), "paused": ("PAUSED" if row.get("paused") else "NORMAL")}
        for row in equity_daily
    ]
    paused_run, paused_begin, paused_end = _longest_state_run(paused_rows, "paused")
    stagnation: list[str] = []
    if run > STAGNATION_LIMIT and _shadow_trades_between(shadow, begin, end) == 0:
        stagnation.append(f"AccountGuard 连续 {run} 个交易日非 NORMAL 且无影子交易（{begin}–{end}）")
    if paused_run > STAGNATION_LIMIT and _shadow_trades_between(shadow, paused_begin, paused_end) == 0:
        stagnation.append(f"策略暂停连续 {paused_run} 个交易日且无影子交易（{paused_begin}–{paused_end}）")
    if stagnation:
        fail("S4", "；".join(stagnation))
    else:
        ok("S4", f"状态机未停滞（最长非 NORMAL {run} 个交易日，最长暂停 {paused_run} 个交易日）")

    # S5 拒绝原因集中度。
    reasons = dict(stats.get("reject_reasons") or {})
    total = sum(int(value) for value in reasons.values())
    if total > 0:
        name, value = max(reasons.items(), key=lambda pair: int(pair[1]))
        share = int(value) / total
        if share > REJECT_CONCENTRATION:
            warn("S5", f"单一拒绝原因 {name} 占 {share:.0%}（共 {total} 条）")
        else:
            ok("S5", f"拒绝原因分散（最大 {name} {share:.0%}）")
    else:
        ok("S5", "无被拒信号")

    # S6 数据边界：实际读取（已加载）的最大 K 线交易日不得大于 data_end。
    max_day = int(stats.get("max_data_day", 0) or 0)
    if max_day > int(data_end):
        fail("S6", f"实际读取的最大 K 线交易日 {max_day} > data_end {int(data_end)}")
    else:
        ok("S6", f"实际最大 K 线交易日 {max_day} ≤ data_end {int(data_end)}")

    # S7 缓存一致：fold 缓存键必须与当前代码 + 配置 + 数据清单一致。
    stale = [
        str(item.get("file", "?"))
        for item in (fold_cache or [])
        if str(item.get("cache_key", "")) != str(item.get("expected", ""))
    ]
    if stale:
        fail("S7", "fold 缓存键与当前不一致仍被复用：" + "，".join(stale[:6]))
    else:
        ok("S7", "fold 缓存键与当前一致（或本次无缓存复用）")

    # S8 笔数对照：仅在有预登记预期笔数时检查（诊断运行跳过）。
    if expected_trades is None or int(expected_trades) <= 0:
        ok("S8", "无预登记预期笔数，跳过 S8（诊断运行）")
    else:
        actual = len(trades)
        ratio = actual / float(expected_trades)
        if ratio < EXPECTED_RATIO_WARN:
            warn(
                "S8",
                f"样本外实际 {actual} 笔 / 预期 {int(expected_trades)} 笔 = {ratio:.2f} < {EXPECTED_RATIO_WARN}",
            )
        else:
            ok(
                "S8",
                f"样本外实际 {actual} 笔 / 预期 {int(expected_trades)} 笔 = {ratio:.2f}",
            )

    return {
        "verdict": verdict,
        "data_end": int(data_end),
        "trades": len(trades),
        "expected_trades": None if expected_trades is None else int(expected_trades),
        "items": items,
    }


def expected_trades_from_text(text: str) -> int | None:
    """从预登记文件读取 `预期笔数：<整数>` 一行（4-策略研究 第 2 步）。"""
    import re

    match = re.search(r"预期笔数\s*[:：]\s*([0-9]+)", str(text))
    return None if match is None else int(match.group(1))
