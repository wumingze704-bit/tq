"""scripts/audit.py 的自检：恢复路径与成本两项不依赖重跑，直接验证判定逻辑。"""

from __future__ import annotations

import copy

from scripts.audit import _load_context, _rank_prefix_mismatch, check_x10, check_x5, check_x9


def test_audit_x5_recovery_is_reachable() -> None:
    ctx = _load_context()
    result = check_x5(ctx)
    assert result["status"] == "PASS", result


def test_audit_x10_matches_manual_formula() -> None:
    ctx = _load_context()
    result = check_x10(ctx)
    assert result["status"] == "PASS", result
    assert len(result["data"]["checked"]) >= 5


def test_audit_x9_current_rounds_have_sanity() -> None:
    ctx = _load_context()
    result = check_x9(ctx)
    assert result["status"] == "PASS", result


def test_audit_x3_rank_prefix_detects_changed_e_ranking() -> None:
    """X3 必须比较 E 排名（P26、00-排查 X3）：截断日及之前逐周一致，之后的变化不影响前缀。"""
    full = [
        {"day": 20260102, "long": ["c", "m"], "short": ["RM"], "mom": {"c": 0.5, "m": 0.2, "RM": -0.1}},
        {"day": 20260109, "long": ["m"], "short": ["c"], "mom": {"c": -0.4, "m": 0.3}},
    ]
    same = copy.deepcopy(full)
    assert _rank_prefix_mismatch(full, same, 20260109) is None

    changed_prefix = copy.deepcopy(full)
    changed_prefix[0]["long"] = ["m", "c"]
    assert _rank_prefix_mismatch(full, changed_prefix, 20260109) is not None

    changed_future = copy.deepcopy(full)
    changed_future[1]["short"] = ["c", "RM"]
    assert _rank_prefix_mismatch(full, changed_future, 20260102) is None
