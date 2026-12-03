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

1. `ledger.research.archive` 追加一项（generation=1）：第一代 rounds 原样复制（6 个轮次、9 个 run），
   `candidate` 原样复制，`holdout` 原样复制，`conclusion_file = "progress/gen1/CONCLUSION.md"`，
   `void_reason = "GEN1：预热缺陷（每折前约 3 个月指标无效）与第二代设计变更，结果不可比"`。
   归档中未作废的 run 补 `void = "GEN1"`；已有 `void = "D-16"/"D-22"` 的保持原值；全部 run 补 `gen = 1`；`trials` 原样保留。
2. 文件归档（`git mv`，保留历史）：`progress/rounds/R-A.md`、`R-B.md`、`R-C.md`、`R-D.md` → `progress/rounds/gen1/`；
   `progress/CONCLUSION.md` → `progress/gen1/CONCLUSION.md`。`runs/` 下第一代运行目录未移动、未删除；`frozen/` 下无第一代候选。
   `progress/rounds/R-*_freq.json`（信号频次统计）保留在原处，作为只读参考。
3. `research.rounds` 重置为第二代 10 个轮次（R-A、R-B、R-G 批 1；R-C、R-I、R-E 批 2；R-D、R-K 批 3；R-P 批 4；R-H 批 5），全部 `pending`、`trials 0`、`prereg_commit ""`、`runs []`。
4. `research.trials_used = 27` 保持不变；`research.trial_budget = max(100, 40) = 100`；`research.generation = 2`。
5. `candidate` 重置为 `{"id": "", "status": "none", "conditional": false, "files_sha256": {}}`。
6. `reviews.md` 追加 D-GEN1（CLOSED，由第二代设计修复）。

## 第 4 步 留出集处理

### 判定：按分支 1 处理（第一代留出集未被消耗，原区间保留）

第一代 `data.holdout.used = true`，但磁盘证据表明 R-H 从未运行，该标记是"关闭项目后禁止后续运行"的锁，不是消耗记录：

- `ledger.research.rounds` 中 R-H：`status = "exhausted"`、`trials = 0`、`prereg_commit = ""`、`runs = []`。
- `runs/` 下只有 `R-A`、`R-B`、`R-C`、`R-D` 与 `diag`，没有 `R-H` 目录；`progress/rounds/` 下也没有 `R-H.md`（现 `progress/rounds/gen1/`）。
- `progress/gen1/CONCLUSION.md` 第 6~7 行："留出集 2026-06-01 ~ 2026-12-01 **从未读取**（`holdout.used` 置真仅为在关闭项目后禁止任何后续运行误用留出集）"。
- `progress/rounds/gen1/R-A.md`~`R-D.md` 的"数据末端"一栏均为"研究期 research_end = 2026-05-29，留出集本阶段不读取"。

因此 M 第 4 步第 2 条的前提"第一代 R-H 已运行"不成立，按分支 1 执行：留出集区间不变（`2026-06-01 ~ 2026-12-01`），
`research_end` 保持 `20260529`，`setup_steps."8"` 保持 `done`，不写 `data.holdout_min_start`、不记 B-HOLDOUT。
`holdout.used` 重置为 `false`（解除关闭锁），供第二代 R-H 在预登记后一次性使用。

### 结构升级（已写入 ledger）

- `data.snapshot_dir`（字符串）→ `data.snapshot_dirs`（列表）：`["data/raw/20261201"]`。
- 新增 `data.research_start = 0`（由任务 1 c10 写入）、`data.holdout_min_start = 0`、`data.holdout_retry_after = 0`。
- 交易日字段统一为整数 YYYYMMDD：`data.snapshot_end = 20261201`、`data.research_end = 20260529`、
  `data.holdout = {"start": 20260601, "end": 20261201, "used": false}`；归档中的 `holdout` 与各 `runs[].data_end` 同步转整数。
- 归档 `holdout.used` 保留第一代的原始值 `true`（归档是只读的历史快照）。

### 提交备注

第 4 步的账本改动与第 3 步同处一次提交 `2cdc248`（脚本先于提交运行，两步账本改动一起入库）；本文件的文字记录单独提交。

## 第 5 步 ledger 结构升级

1. 顶层字段按 S-准备 第 5 步第 2 条补齐：新增 `date_format`、`migration`、`audit`、`probe.products_file`、`data.*`（第 4 步已做）、
   `shadow.egress_ip`、`shadow.image_built`、`shadow.commit`、`shadow.max_recover_s`、`shadow.max_stop_delay_s`；`schema_version` 待第 7 步最后写入。
2. 任务重开（已 pass 的检查项保留，新增项 pending，任务 status 改为 in_progress）：
   - 任务 1：c8、c9、c10、c11 新增 pending → `in_progress`；
   - 任务 2：c5、c6、c7、c8、c9 新增 pending → `in_progress`；
   - 任务 3：c7、c8、c9、c10、c11 新增 pending → `in_progress`；
   - 任务 4（策略实现，新任务）：c1~c6 全部 pending，status `pending`；
   - 任务 5：第一代 checks 为空、无任何进展 → 按 S 结构重建 c1~c5 全部 pending，status `pending`。
3. `setup_steps."6"`、`"7"` 改为 `pending`（需要全市场品种发现与新快照）；`"8"` 保持 `done`；`setup_done` 保持 `true`。
4. `stage = "build"`；`halt_reason = ""`。
5. `migration.from_schema = 1`、`migration.date = "2026-12-03"`、`migration.done = false`、`migration.pending_checks = []`；
   `audit.verdict = "none"`、其余 `audit` 字段为空。本步提交哈希写入 `migration.commit`（见下一条提交）。
6. blockers：B-FEE 关闭（第二代以 `costs.toml [broker]` 规则固定费率，设计 §7.2）；B-SNAP 保持 closed；无新增 blocker。

