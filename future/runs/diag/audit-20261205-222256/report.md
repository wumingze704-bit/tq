# 量化陷阱自动检查（kind=diagnostic, trials=0）

| 编号 | 结果 | 说明 |
| --- | --- | --- |
| X5 | PASS | HALT_NEW / 策略暂停 / LOCKED 恢复路径可达，S4 未误报 |
| X9 | PASS | 未作废运行 0 个：sanity 均非 FAIL，S8 异常均有排查结论 |
| X10 | PASS | 5 个品种 × 开/平/平今 的手续费与 §7.2 手算一致 |

P31、P32 为报告声明项，审阅位置：`backtest/engine.py`（快照字段只按 §7.2/§7.1 使用）、
`backtest/run.py` 的 `meta.json`（data_snapshot 与幸存者偏差声明见研究轮次文档）。