stage: research

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 当前状态

第二代，**research 阶段**（build 已完成）：任务 1~4 全部 done；任务 5（实盘工程与本地模拟）in_progress，
research 阶段只做不依赖凭据与候选的离线填充（已交付状态持久化、告警、人工控制、订单执行与换月、TqSdk 适配层、
日报周报、守护与部署脚本、Dockerfile / docker-compose）。

R-A 的正式 Walk-Forward 作业 `r_a_wf3_1206`（2026-12-06 19:03:40 启动，12 h 上限）仍在后台运行，
尚无折输出（run 目录只有空 `folds/`）；不作判定、不计试验。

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
| 5 实盘工程与本地模拟 | in_progress | c1 pass；已交付 `cta/state.py`、`cta/alert.py`、`cta/control.py`、`scripts/ctl.py`、`cta/execution.py`、`cta/broker/tq.py`、`cta/report.py`、`scripts/supervise.py`、`scripts/healthcheck.py`、`scripts/export_journal.py`、`Dockerfile`、`docker-compose.yml` 及测试；c2/c4/c5 待 `cta/app.py`，c3 待 paper 阶段 |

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

## 复核基线（2026-12-06 D-63/D-64 修复 + 审查后）

- `pytest tests -q`：**639 passed**（151.72 s，含 D-63/D-64 新增 6 项）
- `check_rules.py`：违规 0 / PENDING 0 / 警告 0
- `verify_progress.py`：V1~V23 全部 PASS，FAILURES 0
- `audit`：**PASS**（`head = 1811f0c`，`progress/audits/AUDIT_20261206_D63_D64.md`，X1~X10 全 PASS）
- `last_green_commit` 见 ledger.json

## 待办

- 旧 wf 作业 `r_a_wf3_1206` 已于 22:12 停止（仅 fold_0，未产出 metrics/sanity，不计试验；代码变更后缓存不再复用）。
- 下一步：发 `0` 重跑 R-A wf（新代码：样本内只重放 130 个交易日预热窗口 + 合约序列缓存修复；
  实测 24 个月样本内单尺度 223 s，全程约 3–4 h）
- 之后按队列处理 R-B、R-G、批次 2/3、R-P、R-H
- 任务 5 下一模块：`cta/app.py`（启动参数、主循环、日终调度），随后 `test_app_clock`、`test_app_args`、`test_replay_parity`
