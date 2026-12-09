stage: research

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 当前状态

第二代，**research 阶段**：任务 1~4 全部 done；任务 5（实盘工程与本地模拟）in_progress
（c1 pass；c2/c3/c4/c5 pending，模块代码已落地，缺 `任务5 对照表` 与部分验收复跑）。

研究轮次：**R-A = failed**（2026-12-09 判定，`progress/rounds/R-A.md` §12）；**R-B = in_progress**
（正式 wf 于 2026-12-09 启动，`--scale auto`，trials += 3，`trials_used` 33 → 36）。R-G、R-C、R-I、R-E、
R-D、R-K、R-P、R-H 仍 pending。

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
| 5 实盘工程与本地模拟 | in_progress | c1 pass；c2/c4/c5 待复跑与 `任务5 对照表`；c3 待 paper 阶段 |

## 研究轮次

- R-A（策略 A）：**failed**。唯一未作废运行 `runs/R-A/auto-wf-20261208-190439`（`--scale auto`，trials 3，
  `selected_scale = normal`，sanity WARN）→ 压力 PF 0.029、盈亏比 0.329、胜率 18.18%、笔数 11，
  四项硬门槛全部不达标；参数平原 4.90%、跨环境 13.02%/0.00%、蒙特卡洛 p95 20.54% 通过。不设变体。
- R-B（策略 B）：in_progress；预登记 `e42c67b`（预期笔数 2436，ACTIVE 分布已按 `round_freq.py` 复核一致）。
- R-G（策略 G）：pending，预登记 `d28f9c4`（预期笔数 3747）。
- R-C、R-I、R-E（批次 2）、R-D、R-K（批次 3）、R-P、R-H：pending。
- `trials_used` = 33 / `trial_budget` = 100（作废运行同样计次）。

## 研究闸门与 blocker

- `ledger.audit.verdict = PASS`，`audit.head = 69de379`；决策范围（`cta`、`backtest`、`config/*.toml`、
  `scripts/audit.py`）自该提交起为空 → 闸门通过。
- blockers：B-SNAP、B-FEE、B-AUDIT、B-PERF、B-AUDIT-D65、B-AUDIT-D69 均 closed；无 open blocker。

## 数据

- 原始快照：`data/raw/20261201`、`data/raw/20261203`（17 个基准品种，SHA256 一致）
- 研究区间：20180116–20260529；留出集 20260601–20261201（未使用）
- 全市场候选 77 个主连品种

## 复核基线（2026-12-09 19:20）

- `pytest tests -q`：**648 passed**（126.42 s，job `checks_1209`）
- `check_rules.py`：违规 0 / PENDING 0 / 警告 0
- `verify_progress.py`：V1~V23 全部 PASS，FAILURES 0

## 待办

- R-B：等正式 wf 作业 `r_b_wf_1209` 完成 → 接收 sanity/metrics → 第 3 步第 2) 项诊断（`scripts/diag_round.py`
  + `scripts/diag_summary.py`）→ 按 §7.5 判定
- 之后按队列处理 R-G、批次 2/3、R-P、R-H
- 任务 5 填充工作：`任务5 对照表`（c2）、c4/c5 复跑与补齐

