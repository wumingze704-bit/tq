"""scripts/round_freq.py 的口径测试（计划 4 第四节第 2 步、设计 §7.3 S8）。"""

from __future__ import annotations

import json

from scripts import round_freq


def test_month_keys_cover_first_24_months():
    keys = round_freq._month_keys(20180116, 24)
    assert len(keys) == 24
    assert keys[0] == "201801"
    assert keys[-1] == "201912"


def test_expected_trades_and_active_distribution(tmp_path, monkeypatch, capsys):
    (tmp_path / "funnel.json").write_text(
        json.dumps(
            [
                {"day": 20180105, "strategy": "A", "counts": {"TRIGGERED": 10}},
                {"day": 20190603, "strategy": "A", "counts": {"TRIGGERED": 0}},
                # 窗口外的信号不得计入
                {"day": 20200105, "strategy": "A", "counts": {"TRIGGERED": 99}},
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "equity.csv").write_text(
        "trading_day,active\n20180116,3\n20190603,5\n19990101,0\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        round_freq, "_ledger", lambda: {"data": {"research_start": 20180116, "research_end": 20260529}}
    )
    monkeypatch.setattr(round_freq, "_oos_months", lambda *_args: (72, []))
    assert round_freq.main([str(tmp_path)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["strategies"]["A"]["triggered_total"] == 10
    # 未出现的月份同样计入月均（值为 0），因此 zero_months 是除 201801 外的 23 个月
    assert "201906" in payload["strategies"]["A"]["zero_months"]
    assert len(payload["strategies"]["A"]["zero_months"]) == 23
    assert payload["oos_months"] == 72
    # 10 / 24 × 72 = 30
    assert payload["expected_trades"]["A"] == 30
    assert payload["active"]["days"] == 2
    assert payload["active"]["max"] == 5
