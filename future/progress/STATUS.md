stage: build

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 当前状态

第二代升级（M-升级到第二代）执行中：账本已升级为 schema 2 结构，第一代研究已归档并作废（GEN1），
阶段回到 build，任务 1~4 重开。唯一可信状态见 `progress/ledger.json`。

## 环境

- 解释器：future\.venv\Scripts\python.exe（Python 3.11.9）
- TqSdk 3.10.6，module_path = future\.venv\Lib\site-packages\tqsdk\__init__.py
- git 仓库根：本仓库（沿用），分支 develop，remote origin https://github.com/wumingze704-bit/tq.git

## 第一代归档

- `research.archive[0]`：generation 1，6 个轮次、9 个运行，未作废运行标 `void = "GEN1"`，试验 27 次保留。
- 文件：`progress/rounds/gen1/R-A.md`~`R-D.md`、`progress/gen1/CONCLUSION.md`（只读）。
- 缺陷 D-GEN1（CLOSED，由第二代设计修复）：WF 每折未保留折前预热历史。

## 任务状态

| 任务 | 状态 | 说明 |
| --- | --- | --- |
| 1 基础与数据层 | in_progress | c1~c7 pass；c8~c11 pending（c8 = 第二代配置，下一步） |
| 2 风控与组合 | in_progress | c1~c4 pass；c5~c9 pending |
| 3 回测引擎 | in_progress | c1~c6 pass；c7~c11 pending |
| 4 策略实现 | pending | c1~c6 pending（第二代新增任务） |
| 5 实盘工程与本地模拟 | pending | c1~c5 pending |

## 研究

- 第二代 10 个轮次全部 pending；`trials_used = 27 / 100`（第一代 27 次累计）。
- 留出集：`20260601 ~ 20261201`，未被读取，`used = false`（第二代 R-H 一次性使用）。
- 研究闸门：`audit.verdict = "none"`（尚未审查，需在开始研究前发 00）。

## 数据

- 快照：`data/raw/20261201`（17 个品种，1041 个文件）；`snapshot_dirs` 已按第二代改为列表。
- `research_end = 20260529`；`research_start` 待任务 1 c10 写入。

## 迁移待修（migration.pending_checks）

- `V21`（costs.toml [broker]）→ 任务 1 c8；`R18`（按 trade_start 截断输入）→ 任务 3 c7。

## blockers

- 无 open blocker（B-SNAP、B-FEE 均已关闭）。

## 下一步

- 任务 1 c8（第二代配置结构），随后补做 S-准备 第 6、7 步（全市场品种发现与新快照）。

## 使用者本人要做的事

1. 备份 `future/data/raw/`（免费接口只能取最近 8000 根，过期数据无法重新获取）。
2. 保持 TQ_AUTH_USER / TQ_AUTH_PASSWORD 用户环境变量可用（第 6、7 步需要联网取数）。
