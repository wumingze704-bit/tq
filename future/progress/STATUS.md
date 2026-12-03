stage: build

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 当前状态

第二代 build：S-准备 第 6 步已完成（全市场品种发现），第 7 步（全市场原始快照）后台作业运行中；
任务 1 的 c1~c9 已通过，c10（多快照合并与 research_start）与 c11（次主力/next_main 抽查）等新快照完成。
唯一可信状态见 `progress/ledger.json`。

## 环境

- 解释器：future\.venv\Scripts\python.exe（Python 3.11.9）
- TqSdk 3.10.6，module_path = future\.venv\Lib\site-packages\tqsdk\__init__.py
- git 仓库根：本仓库（沿用），分支 develop，remote origin https://github.com/wumingze704-bit/tq.git

## 任务状态

| 任务 | 状态 | 说明 |
| --- | --- | --- |
| 1 基础与数据层 | in_progress | c1~c9 pass；c10、c11 等第 7 步新快照 |
| 2 风控与组合 | in_progress | c1~c4 pass；c5~c9 pending（模块待迁移，59 项测试待改写） |
| 3 回测引擎 | in_progress | c1~c6 pass；c7~c11 pending（R18 与预热口径、成本口径） |
| 4 策略实现 | pending | c1~c6 pending（第二代新增任务） |
| 5 实盘工程与本地模拟 | pending | c1~c5 pending |

## 品种与数据

- 品种发现（P11，2026-12-03）：permitted_exchanges 共 77 个品种全部可用，`underlying_symbol` 无缺失；
  3 万元时单手保证金 ≤ 5,000 元的有 33 个；`config/universe.toml` 已生成全部 77 个 `[products.*]`。
- 实测（`progress/probe/probe_20261203.json`）：主连 1H 8000 根 2022-03-07 09:00 ~ 2026-12-03 14:00；
  1D 8000 根 2016-01-05 ~ 2026-12-03（`all_beijing_midnight = true`）；`query_his_cont_quotes` n=2000 完整；
  TqBacktest 免费版可用；`get_trading_status` 实测可用但本项目仍禁用（DC-03）。
- 数据快照：`data/raw/20261201`（17 个品种、1041 个文件、0 失败）；`data/raw/20261203` 由后台作业生成中（77 个品种）。
- 留出集：`20260601 ~ 20261201`，未读取，`used = false`；`research_end = 20260529`。

## 研究

- 第二代 10 个轮次全部 pending；`trials_used = 27 / 100`（第一代累计）。
- 研究闸门：`audit.verdict = "none"`（开始研究前需发 00）。

## 最近一次自检

- pytest：302 passed、59 xfailed、23 xpassed（guard_run 900 秒）。
- check_rules：违规 0、PENDING 3（R18）、警告 0。
- verify_progress：FAILURES 0。

## blockers

- 无 open blocker。

## 后台作业

- `snapshot`（pid 48508，timeout 43200）：`scripts/snapshot_raw.py --date 20261203 --products-file progress/probe/products_20261203.json`，
  日志 `logs/jobs/snapshot.log`。完成后由 0-总控 核对清单并推进任务 1 c10、c11，随后第 8 步不重做（留出集已划定）。

## 下一步

1. 下一次会话先 `job.py status`：作业未完成则继续离线工作；完成后核对其清单并提交 `future: 准备 第7步 原始数据快照`。
2. 任务 1 c10（多快照 sync_data 合并 + research_start）→ c11（次主力/next_main 抽查）。
3. 之后按 1 → 2 → 3 → 4 推进。

## 使用者本人要做的事（仅第八节 B 类；A 类已授权 AI 代办并记入 log.md）

1. 保持 TQ_AUTH_USER / TQ_AUTH_PASSWORD 可用；实盘阶段再提供 TQ_BROKER_ID / TQ_ACCOUNT_ID / TQ_ACCOUNT_PASSWORD。
2. 服务器部署目录下的 `.env` 由你本人填写凭据（AI 只创建不含值的 `.env.example`）。
3. 后续阶段：向徽商期货报备（运行位置"云服务器（东京）"、登记 IP 124.156.217.239）并完成入金；
   在 `progress/approvals/` 创建 `SHADOW_TARGET.json` 与 `APPROVE_LIVE_SMALL/FULL.txt`。
