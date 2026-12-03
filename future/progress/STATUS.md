stage: build

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 当前状态

第二代 build：任务 1 的 c1~c8 已通过（c8 = 第二代配置与模型，2026-12-03 完成），
c9~c11 等待 S-准备 第 6、7 步的全市场品种发现与新快照。唯一可信状态见 `progress/ledger.json`。

## 环境

- 解释器：future\.venv\Scripts\python.exe（Python 3.11.9）
- TqSdk 3.10.6，module_path = future\.venv\Lib\site-packages\tqsdk\__init__.py
- git 仓库根：本仓库（沿用），分支 develop，remote origin https://github.com/wumingze704-bit/tq.git

## 任务状态

| 任务 | 状态 | 说明 |
| --- | --- | --- |
| 1 基础与数据层 | in_progress | c1~c8 pass；c9~c11 pending（等 products_file 与新快照） |
| 2 风控与组合 | in_progress | c1~c4 pass；c5~c9 pending（配置已切第二代，模块待迁移） |
| 3 回测引擎 | in_progress | c1~c6 pass；c7~c11 pending（R18 与预热口径、成本口径） |
| 4 策略实现 | pending | c1~c6 pending（第二代新增任务） |
| 5 实盘工程与本地模拟 | pending | c1~c5 pending |

## 配置（第二代）

- `config/settings.toml`：比例键 per_trade_pct / caution_r_pct / per_lot_margin_pct / pool_feasible_ratio、
  equity_ref_days、[guard].bt_lock_days、[portfolio].priority_base = 9、[position].max_products_cap = 4。
- `config/universe.toml`：[pool] mode=dynamic + permitted_exchanges + benchmark，[products.*] 17 个（全市场补齐属 c9）。
- `config/strategies.toml`：A、B、C、D、E、G、I、K 八策略三档参数，risk_period 按 §2.5，无 products 键。
- `config/costs.toml`：[broker] 徽商期货（fee_ratio 0.0001、close_today_mult 3.0、margin_add 0.01）由加载校验与 V21 强制。

## 研究

- 第二代 10 个轮次全部 pending；`trials_used = 27 / 100`（第一代累计）。
- 留出集：`20260601 ~ 20261201`，未读取，`used = false`。
- 研究闸门：`audit.verdict = "none"`（开始研究前需发 00）。

## 数据

- 快照：`data/raw/20261201`（17 个品种，1041 个文件）；`research_end = 20260529`；`research_start` 待 c10 写入。

## 迁移待修（migration.pending_checks，60 项）

- `R18` → 任务 3 c7。
- `pytest::` 59 项：任务 2 c5（test_universe）、任务 2 c6（test_risk）、任务 2 c9（test_portfolio）、
  任务 3 c7（test_engine、test_costs）、任务 3 c8（test_sim_broker）。

## 最近一次自检

- pytest：301 passed、59 xfailed、23 xpassed（guard_run 900 秒）。
- check_rules：违规 0、PENDING 3（R18）、警告 0。
- verify_progress：FAILURES 0（V11、V21 PASS）。
- 最近提交：`future: 任务1 c8 第二代配置与模型`。

## blockers

- 无 open blocker。OPS-DEFER：setup_steps 6、7 的联网部分因 K12 运维时段顺延到下一次非 18:55–19:35 的会话。

## 下一步

1. 下一次会话先补做 S-准备 第 6 步（全市场品种发现）与第 7 步（新快照）。
2. 然后任务 1 c9（全市场 [products.*]）→ c10（多快照 sync_data + research_start）→ c11（次主力/next_main 抽查）。
3. 之后按 1 → 2 → 3 → 4 推进。

## 使用者本人要做的事

1. 备份 `future/data/raw/`（免费接口只能取最近 8000 根，过期数据无法重新获取）。
2. 保持 TQ_AUTH_USER / TQ_AUTH_PASSWORD 可用（第 6、7 步与后续同步需要联网）。
3. 若在 18:55–19:35 发起会话，联网步骤会自动顺延，属正常。
