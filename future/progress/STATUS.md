stage: research

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 当前状态

第二代，**research 阶段**（build 已完成）：任务 1~4 全部 done；任务 5（实盘工程与本地模拟）in_progress
（c1 pass，c2/c3/c4/c5 pending；c3 等 paper 阶段）。

R-A 正式 Walk-Forward 已跑完（`runs/R-A/auto-wf-20261207-200839`，2026-12-08 00:09 结束，trials 3，
`trials_used` = 30）。`sanity.json` = FAIL（唯一 FAIL 项 S3「折6:首信号+49日」）→ 该运行按规则页 Q3 作废
（`void = D-69`），**不得据此判定 R-A**。

缺陷与设计变更：**D-69（CLOSED）/ DC-13** —— S3 的冷启动判定改为「样本外首笔 TRIGGERED 距 `trade_start`」，
逐折首笔距离降为报告指标，另新增「整折零信号而其他折正常」的 FAIL 条件；`backtest/sanity.py` 与
`design/05-backtest-rollout.md` §7.3 已同步，测试新增 4 项。该改动属决策范围 → **研究闸门失效**，
需重新发送 `00-排查-独立安全审查.txt` 取得 PASS 后才能重跑 R-A。

## 环境

- 解释器：`future\.venv\Scripts\python.exe`（Python 3.11.9）；TqSdk 3.10.6
- git 仓库根：本仓库；分支 develop；remote origin 与 tokyo-mirror

## 任务状态

| 任务 | 状态 | 说明 |
| --- | --- | --- |
| 1 基础与数据层 | done | c1~c11 全 pass |
| 2 风控与组合 | done | c1~c9 全 pass |
| 3 回测引擎 | done | c1~c11 全 pass |
| 4 策略实现 | done | c1~c6 全 pass（8 个策略真实数据诊断 WARN、无 FAIL） |
| 5 实盘工程与本地模拟 | in_progress | c1 pass；c2/c4/c5 待 `cta/app.py`，c3 待 paper 阶段 |

## 研究轮次

- R-A（策略 A）：in_progress；预登记 `7464149`；运行 1 次（`auto-wf-20261207-200839`，trials 3）已作废（D-69），
  待审查 PASS 后重跑（trials += 3）
- R-B（策略 B）：pending，预登记 `e42c67b`（预期笔数 2436）
- R-G（策略 G）：pending，预登记 `d28f9c4`（预期笔数 3747）
- R-C、R-I、R-E（批次 2）、R-D、R-K（批次 3）、R-P、R-H：pending
- `trials_used` = 30 / `trial_budget` = 100（作废运行同样计次）

## 研究闸门与 blocker

- `ledger.audit.verdict = PASS`，`audit.head = a484c91`，但 `backtest/sanity.py`（DC-13）已在审查后修改 →
  **闸门当前不通过**，需重新发 `00`
- blockers：B-SNAP、B-FEE、B-AUDIT、B-PERF、B-AUDIT-D65 均 closed；**B-AUDIT-D69 open（owner=user）**

## 数据

- 原始快照：`data/raw/20261201`、`data/raw/20261203`（17 个基准品种，SHA256 一致）
- 研究区间：20180116–20260529；留出集 20260601–20261201（未使用）
- 全市场候选 77 个主连品种；交易池规则 2 使部分品种 EXCLUDED

## 复核基线（2026-12-08 02:05）

- `pytest tests -q`：**647 passed**（140.86 s，经 job.py `checks_1208c`，UTF-8 环境）
- `check_rules.py`：违规 0 / PENDING 0 / 警告 0
- `verify_progress.py`：V1~V23 全部 PASS，FAILURES 0
- 证据：`progress/probe/sanity_recheck_20261208.json`（DC-13 的 S3 重算，只作证据，不用于判定）

## 待办

- 发送 `00-排查-独立安全审查.txt` 取得 PASS（审查需覆盖 `backtest/sanity.py` 的 DC-13 改动）→ blocker `B-AUDIT-D69` 关闭
- 审查 PASS 后重跑 R-A 正式 wf：
  `.venv/Scripts/python.exe -m backtest.run --round R-A --strategies A --scale auto --mode wf --cost base`
  （**运行期间不得提交任何代码**：缓存键含提交号，设计 §7.10 P12）
- R-A 完成后按 4 号指令第 3 步第 2) 项做诊断，再按设计 §7.5 判定
- 之后按队列处理 R-B、R-G、批次 2/3、R-P、R-H
- 任务 5 下一模块：`cta/app.py`（启动参数、`--frozen` 与 SHA256SUMS 校验、CANDIDATE conditional、主循环与日终调度）
