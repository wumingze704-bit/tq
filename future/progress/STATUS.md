stage: research

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 当前状态

第二代，**research 阶段**（build 已完成）：任务 1~4 全部 done；任务 5（实盘工程与本地模拟）pending，
research 阶段只做离线填充，paper 阶段完成。
R-A 的正式 Walk-Forward 正在后台运行（作业 `r_a_wf2`），R-B、R-G 已完成预登记等待运行。

## 环境

- 解释器：future\.venv\Scripts\python.exe（Python 3.11.9）；TqSdk 3.10.6
- git 仓库根：本仓库（沿用），分支 develop，remote origin 与 tokyo-mirror

## 任务状态

| 任务 | 状态 | 说明 |
| --- | --- | --- |
| 1 基础与数据层 | done | c1~c11 全 pass |
| 2 风控与组合 | done | c1~c9 全 pass |
| 3 回测引擎 | done | c1~c11 全 pass |
| 4 策略实现 | done | c1~c6 全 pass（8 个策略真实数据诊断 WARN、无 FAIL） |
| 5 实盘工程与本地模拟 | pending | research 阶段只做离线填充；paper 阶段完成 |

## 研究轮次

- R-A（策略 A）：in_progress，预登记 `7464149`；wf 两次作业均因 D-59（准备阶段性能）中止，待修复后重跑
- R-B（策略 B）：pending，预登记 `e42c67b`（预期笔数 2436）
- R-G（策略 G）：pending，预登记 `d28f9c4`（预期笔数 3747）
- R-C、R-I、R-E（批次 2）、R-D、R-K（批次 3）、R-P、R-H：pending
- `trials_used` = 27 / `trial_budget` = 100（第一代归档的作废运行同样计入；本次被中止的 wf 未产生结果，不计试验）

## 研究闸门与 blocker

- 研究闸门**已通过**：`ledger.audit.verdict = PASS`（audit.head `637c081`，2026-12-06），
  决策范围内 `637c081..HEAD` 无改动。**B-AUDIT 已关闭**（提交 `f90d366`）。
- **B-PERF（owner=ai，open）**：D-59 回测准备阶段性能缺陷——一次 wf 的 36 个样本内 run 各自冷启动重读 72 品种
  全部历史合约，单轮 wf 实测外推约 24 小时，超过作业上限（`r_a_wf2` 只完成 5/12 折后按 PID 结束）。
  修复涉及 `cta/data/roll.py`、`backtest/`（决策范围）→ 修好且测试全绿后须重新发 `00` 取得 PASS。

## 数据

- 原始快照：data/raw/20261201、data/raw/20261203（17 个基准品种 SHA256 一致）
- 研究区间：20180116–20260529；留出集 20260601–20261201（未使用）
- 全市场 77 个主连品种；仅 LR 缺保证金快照，交易池规则 2 判 EXCLUDED

## 复核基线（2026-12-06 本会话）

- pytest：524 passed（job `pytest_s1`，54.92 s）；check_rules：违规 0 / PENDING 0 / 警告 0；verify_progress：V1~V23 PASS、FAILURES 0
- `last_green_commit` = `9f63371`
- 单策略诊断中 `guard_halt_new` 长期占拒绝原因 86%~96%（设计 §4.7 的 HALT_NEW 恢复条件为「冷却满 + 影子累计 > 0R」），
  属策略无正期望时的保护性停开仓；判定单策略轮次时须按 Q4 记录其后果（笔数远低于预期、S8 WARN）。

## 待办

- 修复 D-59（`RollMap` 合约序列缓存按 (合约, 周期) 存全量、`end` 只在切片生效；一次 wf 内共享 Market/RollMap 缓存）→ 测试全绿
- 修好后重新发 `00-排查-独立安全审查.txt` 取得 PASS（决策范围已变更），再重跑 R-A 并判定
- 之后按队列处理 R-B、R-G，再进入批次 2、3 与 R-P、R-H

