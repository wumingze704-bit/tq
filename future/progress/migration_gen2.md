# 第一代 → 第二代升级记录（只追加）

## 第 1 步 前置与快照

- 日期：2026-12-03。
- `ledger.stage = "closed"`（来源：ledger.json `stage`）→ 属于允许升级的取值 {setup, build, research, closed}。
- `state/app.pid`、`state/supervise.pid` 均不存在（来源：`Get-ChildItem state -Filter *.pid` 无输出）→ 没有本项目的执行器在运行。
- H0 = `80ed07f`（提交信息 `future: 接收未提交改动`，内容 = 使用者交付的第二代设计文档、plan 更新与工作区其余未提交内容；等同 M 第 1 步第 2 条的"升级前快照"，因 0-总控 二.4 要求先接收未提交改动，故未再产生空提交）。

## 第 2 步 识别第一代状态

来源约定：`ledger.<路径>` 指 future/progress/ledger.json 的字段；其余注明文件路径。全部取自 H0 时的磁盘内容。

### 账本顶层

- `stage = "closed"`、`halt_reason = ""`、`setup_done = true`、`capital_cny = 30000`、`last_green_commit = "3ec3905"`（来源：ledger 同名字段）。
- `schema_version` 缺失、`migration` 缺失（来源：ledger 顶层键；因此由 0-总控 二.3 调用本指令）。

### setup_steps

1~9 全部 `done`（来源：`ledger.setup_steps`）。

### tasks

| 任务 | status | checks（来源 `ledger.tasks.<N>.checks`） |
| --- | --- | --- |
| 1 基础与数据层 | done | c1~c7 全部 `pass` |
| 2 风控与组合 | done | c1~c4 全部 `pass` |
| 3 回测引擎 | done | c1~c6 全部 `pass` |
| 4 策略实现 | 不存在（第二代新增任务） | — |
| 5 实盘工程与本地模拟 | pending | checks 为空 `{}`（未进入 paper 阶段） |

### 研究轮次（来源 `ledger.research.rounds`）

| 轮次 | status | trials | prereg_commit | selected_scale | runs 数 | 各 run（kind / pass / void） |
| --- | --- | --- | --- | --- | --- | --- |
| R-A | failed | 9 | 4406218 | normal | 3 | `runs/R-A/auto-wf-20261202-073343` wf / pass=false / void=D-16；`runs/R-A/auto-wf-20261202-184700` wf / pass=false / void=D-22；`runs/R-A/auto-wf-20261202-231700` wf / pass=false / 无 void |
| R-B | failed | 6 | e6f94b1 | aggressive | 2 | `runs/R-B/auto-wf-20261202-192905` wf / pass=false / void=D-22；`runs/R-B/auto-wf-20261202-232414` wf / pass=false / 无 void |
| R-C | failed | 6 | 6e6aa58 | conservative | 2 | `runs/R-C/auto-wf-20261202-201416` wf / pass=false / void=D-22；`runs/R-C/auto-wf-20261202-233032` wf / pass=false / 无 void |
| R-D | failed | 6 | ab6a3bb | aggressive | 2 | `runs/R-D/auto-wf-20261202-221323` wf / pass=false / void=D-22；`runs/R-D/auto-wf-20261202-234053` wf / pass=false / 无 void |
| R-P | exhausted | 0 | "" | "" | 0 | — |
| R-H | exhausted | 0 | "" | "" | 0 | — |

- `trials_used = 27`、`trial_budget = 40`（来源 `ledger.research`）。
- `candidate = {"id": "", "status": "none", "conditional": false, "files_sha256": {}}`（来源 `ledger.candidate`）。

### 数据

- `data.snapshot_dir = "data/raw/20261201"`、`data.snapshot_end = "2026-12-01"`、17 个品种、`data.research_end = "2026-05-29"`、
  `data.holdout = {"start": "2026-06-01", "end": "2026-12-01", "used": true}`（来源 `ledger.data`）。

### 结论文件与 blockers

- `progress/CONCLUSION.md` 存在，第一行 `结论：无可上线候选`（来源：文件第 1 行）。
- open blockers：B-FEE（owner=user）。B-SNAP 已 closed。（来源 `ledger.blockers`）

## 第 3 步 归档第一代研究

（执行记录见下方"执行明细"。）
