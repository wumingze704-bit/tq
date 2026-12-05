# 量化陷阱自动检查（kind=diagnostic, trials=0）

| 编号 | 结果 | 说明 |
| --- | --- | --- |
| X6 | PASS | 两次运行的 trades 与 metrics.summary 完全一致 |
| X7 | FAIL | ConfigError: C4：caution_r_pct 0.0133 不得高于 per_trade_pct 0.01 |
| X8 | PASS | 实际读取的最大 K 线交易日 20260529 ≤ data_end 20260529 |

P31、P32 为报告声明项，审阅位置：`backtest/engine.py`（快照字段只按 §7.2/§7.1 使用）、
`backtest/run.py` 的 `meta.json`（data_snapshot 与幸存者偏差声明见研究轮次文档）。