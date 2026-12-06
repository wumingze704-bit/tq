stage: research

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 当前状态

第二代，**research 阶段**（build 已完成）：任务 1~4 全部 done；任务 5（实盘工程与本地模拟）in_progress，
research 阶段只做不依赖凭据与候选的离线填充（已完成状态持久化、告警、人工控制、订单执行与换月四个模块）。

R-A 的正式 Walk-Forward 因 D-59（wf 准备阶段性能缺陷）两次中止，2026-12-06 已修复（`662f963`、`564b7fb`），
D-60（缓存越过 data_end）修复后第二轮独立审查 PASS（`audit.head = 7460c3e`）。
本轮研究闸门复核：`git diff --name-only 7460c3e HEAD` 在决策范围内为空 → 闸门通过，R-A wf 已重新启动。

任务 5 离线填充已交付：`cta/state.py`、`cta/alert.py`、`cta/control.py`、`cta/execution.py`、`cta/broker/tq.py`
及对应测试；c1 已 pass，其余（`cta/app.py`、`cta/report.py`、对账、部署文件）待做。

## 环境

- 解释器：`future\.venv\Scripts\python.exe`（Python 3.11.9）；TqSdk 3.10.6
- git 仓库根：本仓库；分支 develop；remote origin 与 tokyo-mirror

## 任务状态

| 任务 | 状态 | 说明 |
| --- | --- | --- |
| 1 基础与数据层 | done | c1~c11 全 pass |
| 2 风控与组合 | done | c1~c9 全 pass |
| 3 回测引擎 | done | c1~c11 全 pass |
| 4 策略实现 | done | c1~c6 全 pass；8 个策略真实数据诊断 WARN、无 FAIL |
| 5 实盘工程与本地模拟 | in_progress | c1 pass；已交付 `cta/state.py`、`cta/alert.py`、`cta/control.py`、`scripts/ctl.py`、`cta/execution.py`、`cta/broker/tq.py` 及测试；c2/c4/c5 待 `cta/app.py`，c3 待 paper 阶段 |

## 研究轮次

- R-A（策略 A）：in_progress，预登记 `7464149`；正式 wf 作业 `r_a_wf3_1206`（19:03:40 启动，12 h 上限）
- R-B（策略 B）：pending，预登记 `e42c67b`（预期笔数 2436）
- R-G（策略 G）：pending，预登记 `d28f9c4`（预期笔数 3747）
- R-C、R-I、R-E（批次 2）、R-D、R-K（批次 3）、R-P、R-H：pending
- `trials_used` = 27 / `trial_budget` = 100（第一代归档的作废运行同样计次；本次中止的 wf 无结果、不计试验）

## 研究闸门与 blocker

- `ledger.audit.verdict = PASS`（`audit.head = 7460c3e`，2026-12-06 第二轮），决策范围自此无变更 → 闸门通过
- blockers：全部 closed（B-SNAP、B-FEE、B-AUDIT、B-PERF）

## 数据

- 原始快照：`data/raw/20261201`、`data/raw/20261203`（17 个基准品种，SHA256 一致）
- 研究区间：20180116–20260529；留出集 20260601–20261201（未使用）
- 全市场候选 77 个主连品种；交易池规则 2 使部分品种 EXCLUDED

## 复核基线（2026-12-06 本会话）

- `pytest tests -q`：**620 passed**（59.19 s，含 `tests/test_tq_broker.py` 19 项、`tests/test_report.py` 4 项）
- `check_rules.py`：违规 0 / PENDING 0 / 警告 0
- `verify_progress.py`：V1~V23 全部 PASS，FAILURES 0
- `last_green_commit` 见 ledger.json

## 待办

- 等 `r_a_wf3_1206` 完成 → 读 `sanity.json` / `meta.json` → 压力与极端成本、蒙特卡洛、参数平原、
  跨品种一致性、分组、固定全池对照、TqBacktest 交叉验证 → 按设计 §7.5 判定 R-A
- 之后按队列处理 R-B、R-G、批次 2/3、R-P、R-H
