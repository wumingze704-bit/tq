stage: research

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 当前状态

第二代，**research 阶段**：任务 1~4 全部 done；任务 5（实盘工程与本地模拟）in_progress
（c1 pass；c2/c4/c5 pending；`cta/app.py` 仍为空壳，缺口清单见 `progress/reviews.md` 的「任务5 对照表」）。
研究轮次：**R-A = pending**（2026-12-11 重跑 `runs/R-A/auto-wf-20261211-010046` 因 D-75 作废，`progress/rounds/R-A.md` §14）；
**R-B = in_progress**（正式 wf 已按 D-72 作废，不作判定，`R-B.md`）。R-G、R-C、R-I、R-E、R-D、R-K、R-P、R-H 仍 pending。

## 环境

- 解释器：`future\.venv\Scripts\python.exe`（Python 3.11.9）；TqSdk 3.10.6
- git 仓库根：本仓库；分支 develop；remote origin 与 tokyo-mirror

## 任务状态

| 任务 | 状态 | 说明 |
| --- | --- | --- |
| 1 基础与数据层 | done | c1~c11 全 pass |
| 2 风控与组合 | done | c1~c9 全 pass |
| 3 回测引擎 | done | c1~c11 全 pass |
| 4 策略实现 | done | c1~c6 全 pass |
| 5 实盘工程与本地模拟 | in_progress | c1 pass；c2/c4/c5 待补（app 层）；c3 待 paper 阶段 |

## 研究轮次

- R-A（策略 A）：**pending**。`runs/R-A/auto-wf-20261211-010046` 标 `void = "D-75"`（FLATTEN→LOCKED 恢复路径缺失）；
  `runs/R-A/auto-wf-20261208-190439` 标 `void = "D-72"`。`trials = 9`。
- R-B（策略 B）：**in_progress**。正式 wf `runs/R-B/auto-wf-20261209-192656` 已标 `void = "D-72"`，不作判定。
- `trials_used` = 39 / `trial_budget` = 100（作废运行同样计次）。
- R-G、R-C、R-I、R-E、R-D、R-K、R-P、R-H：pending。

## 研究闸门与 blocker

- `ledger.audit.verdict = PASS`、`audit.head = 54acfa7`，但 D-75 修复修改了决策范围
  （`backtest/engine.py`、`tests/test_engine.py`）→ **闸门已过期**；`B-AUDIT-D75`（owner=user）open。
- 下一步必须先发 `00-排查-独立安全审查.txt`，取得 PASS 后再发 `0` 重跑 R-A、R-B。

## 数据

- 原始快照：`data/raw/20261201`、`data/raw/20261203`（17 个基准品种，SHA256 一致）
- 研究区间：20180116–20260529；留出集 20260601–20261201（未使用）
- 全市场候选：77 个主连品种

## 复核基线（2026-12-11）

- `pytest tests -q`：**653 passed**（114.58 s，0 failed / 0 xfail）
- `check_rules.py`：违规 0 / PENDING 0 / 警告 0
- `verify_progress.py`：V1~V23 全部 PASS，FAILURES 0
- 已关闭缺陷：D-75（FLATTEN→LOCKED 回测恢复路径，提交 `9e3e1b6`）；D-72（影子账本止损）；设计变更：DC-14

## 待办

1. 使用者发送 `00-排查-独立安全审查.txt`，取得 PASS（决策范围含 D-75 的改动）
2. 之后发 `0`：按队列重跑 R-A（trials += 3）、R-B（trials += 3），再处理 R-G、批次 2/3、R-P、R-H
3. 任务5 填充：`cta/app.py`（§6.5 调度、§6.6 启动参数、§6.3 启动恢复 2–5）与
   `tests/test_app_args.py`、`tests/test_app_clock.py`、`tests/test_replay_parity.py`、`tests/test_roll_live.py`
