"""scripts/audit.py 的自检：恢复路径与成本两项不依赖重跑，直接验证判定逻辑。"""

from __future__ import annotations

from scripts.audit import _load_context, check_x10, check_x5, check_x9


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
