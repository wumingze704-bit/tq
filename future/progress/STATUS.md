stage: build

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 当前状态

第二代 build：S-准备 已完成（第 6 步全市场品种发现、第 7 步全市场原始快照、第 8 步留出集）；
任务 1（基础与数据层）11 项检查全部 pass，状态 done。当前按 1 → 2 → 3 → 4 推进，下一项为任务 2。
唯一可信状态见 `progress/ledger.json`。

## 环境

- 解释器：future\.venv\Scripts\python.exe（Python 3.11.9）
- TqSdk 3.10.6，module_path = future\.venv\Lib\site-packages\tqsdk\__init__.py
- git 仓库根：本仓库（沿用），分支 develop，remote origin https://github.com/wumingze704-bit/tq.git；
  另有兜底镜像 remote `tokyo-mirror` = tokyo:~/backup/future.git（本机直连 GitHub 失败时使用）

## 任务状态

| 任务 | 状态 | 说明 |
| --- | --- | --- |
| 1 基础与数据层 | done | c1~c11 全 pass（c10 多快照合并 + research_start；c11 次主力/next_main 真数据抽查） |
| 2 风控与组合 | in_progress | c1~c4 pass；c5~c9 pending（第二代迁移，测试待改写） |
| 3 回测引擎 | in_progress | c1~c6 pass；c7~c11 pending（R18 与预热口径、成本口径） |
| 4 策略实现 | pending | c1~c6 pending（第二代新增任务） |
| 5 实盘工程与本地模拟 | pending | c1~c5 pending |

## 品种与数据

- 品种发现（P11，2026-12-03）：permitted_exchanges 共 77 个品种，`config/universe.toml` 已生成全部 `[products.*]`；
  3 万元时单手保证金 ≤ 5,000 元的有 33 个。
- 实测（`progress/probe/probe_20261203.json`）：主连 1H 8000 根 2022-03-07 09:00 ~ 2026-12-03 14:00；
  1D 8000 根 2016-01-05 ~ 2026-12-03（`all_beijing_midnight = true`）；`query_his_cont_quotes` n=2000 完整；
  TqBacktest 免费版可用；`get_trading_status` 实测可用但本项目仍禁用（DC-03）。
- 数据快照：`data/raw/20261201`（17 品种、1041 文件、0 失败）与 `data/raw/20261203`（77 品种、5389 文件）。
  20261203 的 120 条失败全部是 `等待 K 线超时（25 秒无已结算数据）`，仅涉及 JR、LR、PM、RI、WH、ZC 六个不活跃品种
  （如实记入清单、标为不可用，不阻塞）；基准 10 品种全部 `ok`。
  `data.snapshot_end` 仍为 20261201（留出集划定基准，永不修改）。
- 本地库（2026-12-04 重建）：两个快照合并 5309 个序列、5,785,620 行；质量门禁拒绝 2 项（`DCE.b1901`，快照 `low = 0.0`）。
  基准 10 品种复权 1H `max_error_ticks = 0.0`、`KQ.i@` 相关系数 0.9764–0.9950（无 WATCH）。
- 研究窗口：`research_start = 20180116`、`research_end = 20260529`（2027 个交易日、Walk-Forward 12 折）。
- 留出集：`20260601 ~ 20261201`，未读取，`used = false`。

## 研究

- 第二代 10 个轮次全部 pending；`trials_used = 27 / 100`（第一代累计）。
- 研究闸门：`audit.verdict = "none"`（开始研究前需发 00）。

## 最近一次自检

- pytest：311 passed、59 xfailed、23 xpassed（guard_run 900 秒）。
- check_rules：违规 0、PENDING 3（R18）、警告 0。
- verify_progress：FAILURES 0。

## blockers

- 无 open blocker。

## 后台作业

- `snapshot`：已完成（2026-12-03，`exit_code = 1` 仅为 6 个不活跃品种 `partial`），清单已入库。
- `sync_c10b`：已完成（2026-12-04，`exit_code = 0`），数据报告 `progress/data_manifest/report_20261203.json`。

## 下一步

1. 任务 2 第二代（c5 Universe、c6 RiskEngine、c7 StopManager、c8 AccountGuard、c9 Portfolio）与 59 项待改写测试。
2. 任务 3 c7~c11（R18、预热口径、成本口径），任务 4 c1~c6。
3. 进入研究前需要发 00（`audit.verdict = "none"`）。


## 使用者本人要做的事（仅第八节 B 类；A 类已授权 AI 代办并记入 log.md）

1. 保持 TQ_AUTH_USER / TQ_AUTH_PASSWORD 可用；实盘阶段再提供 TQ_BROKER_ID / TQ_ACCOUNT_ID / TQ_ACCOUNT_PASSWORD。
2. 服务器部署目录下的 `.env` 由你本人填写凭据（AI 只创建不含值的 `.env.example`）。
3. 后续阶段：向徽商期货报备（运行位置"云服务器（东京）"、登记 IP 124.156.217.239）并完成入金；
   在 `progress/approvals/` 创建 `SHADOW_TARGET.json` 与 `APPROVE_LIVE_SMALL/FULL.txt`。
