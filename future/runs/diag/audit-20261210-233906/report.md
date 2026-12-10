# 量化陷阱自动检查（kind=diagnostic, trials=0）

| 编号 | 结果 | 说明 |
| --- | --- | --- |
| X3 | PASS | 截断不变：5 个截断日的 Regime、交易池、E_ref、ry、E 排名与净值在 d 及之前逐项一致 |

P31、P32 为报告声明项，审阅位置：`backtest/engine.py`（快照字段只按 §7.2/§7.1 使用）、
`backtest/run.py` 的 `meta.json`（data_snapshot 与幸存者偏差声明见研究轮次文档）。