# 量化陷阱自动检查（kind=diagnostic, trials=0）

| 编号 | 结果 | 说明 |
| --- | --- | --- |
| X1 | PASS | 切片等价：3 个 trade_start 的仲裁前信号逐条一致 |
| X2 | PASS | 预热充分：12 折、72 个（折, 品种）样本的样本外首根指标均有效 |
| X3 | PASS | 截断不变：5 个截断日的 Regime、交易池、E_ref、ry、E 排名与净值在 d 及之前逐项一致 |
| X4 | PASS | 交易池随 E_ref 变化（安全线 5,000 → 10,000，夹层 19 个品种），入金日 E_ref 不跳升 |
| X5 | PASS | HALT_NEW / 策略暂停 / LOCKED 恢复路径可达，S4 未误报 |
| X6 | PASS | 两次运行的 trades 与 metrics.summary 完全一致 |
| X7 | PASS | 修改参数后缓存键变化且 fold 结果重新计算（未复用旧缓存） |
| X8 | PASS | 实际读取的最大 K 线交易日 20260529 ≤ data_end 20260529 |
| X9 | PASS | 未作废运行 0 个：sanity 均非 FAIL，S8 异常均有排查结论 |
| X10 | PASS | 5 个品种 × 开/平/平今 的手续费与 §7.2 手算一致 |

P31、P32 为报告声明项，审阅位置：`backtest/engine.py`（快照字段只按 §7.2/§7.1 使用）、
`backtest/run.py` 的 `meta.json`（data_snapshot 与幸存者偏差声明见研究轮次文档）。