# 量化陷阱自动检查（kind=diagnostic, trials=0）

| 编号 | 结果 | 说明 |
| --- | --- | --- |
| X4 | PASS | 交易池随 E_ref 变化（安全线 5,000 → 10,000，夹层 19 个品种），入金日 E_ref 不跳升 |

P31、P32 为报告声明项，审阅位置：`backtest/engine.py`（快照字段只按 §7.2/§7.1 使用）、
`backtest/run.py` 的 `meta.json`（data_snapshot 与幸存者偏差声明见研究轮次文档）。