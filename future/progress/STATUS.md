stage: build

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 环境

- 解释器：future\.venv\Scripts\python.exe（Python 3.11.9）
- TqSdk 3.10.6，module_path = future\.venv\Lib\site-packages\tqsdk\__init__.py（check_environment.py status=ready）
- git 仓库根：本仓库（沿用），分支 develop，remote origin https://github.com/wumingze704-bit/tq.git

## 准备步骤

| 步 | 状态 |
| --- | --- |
| 1 环境 | done |
| 2 git 与留档快照 | done（快照提交 5b354c3） |
| 3 提取旧实测并删除旧文件 | done |
| 4 工程骨架与配置 | done |
| 5 进度系统与自检脚本 | done |
| 6 TqSdk 免费版实测 | deferred（本会话 19:08 处于运维时段 18:55–19:35，未联网） |
| 7 原始数据快照 | deferred（同上；因此任务 1 的 c4–c6 阻塞） |
| 8 划定留出集 | deferred（依赖第 7 步） |
| 9 收尾 | done（last_green_commit 已更新为 e7f9006） |

## 任务状态

| 任务 | 状态 | 检查项 |
| --- | --- | --- |
| 1 基础与数据层 | in_progress | c1 pass、c2 pass、c3 pass、c7 pass；c4/c5/c6 blocked（等原始快照） |
| 2 风控与组合 | pending | — |
| 3 回测引擎 | pending | — |
| 5 实盘工程与本地模拟 | pending | — |

任务 1 已交付：`cta/config.py`（键名校验、C2–C7、冻结清单、overlay 只收紧）、`cta/models.py`（§2.6 全部结构）、
`cta/clock.py`（交易日归属、T_end/settle_delay、槽位、H4 分组）、`cta/indicators.py`（SMA/EMA/Wilder ATR/Donchian/
Keltner/BOLL+BBW/ADX/RSI/槽位归一量能）、`cta/regime.py`、`cta/data/{store,sync,roll,bars,term}.py`、
`scripts/sync_data.py`（`--from-raw` 与 `--live-pull`），以及测试文件（150 项 pytest 全绿）。

## 复核（2026-12-01）

- `pytest tests -q`（经 guard_run，900 秒）：150 passed
- `scripts/check_rules.py`：违规 0 条，警告 0 条
- `scripts/verify_progress.py`：V1–V18 全 PASS，FAILURES 0
- 缺陷：D-01（regime 日线 ATR 输入错误）、D-02（复权一致性未排除无成交行）、D-03（H4 上午段分组）均 CLOSED，修复提交 e7f9006
- 设计变更：无

## 数据快照与留出集

- 原始快照：未生成（`data/raw/` 为空，setup 第 7 步 deferred）
- 留出集：未划定（ledger.data.research_end / holdout 均为空，holdout.used=false）

## blockers

- B-SNAP（owner=ai，open）：原始数据快照未就绪 → 任务 1 的 c4–c6 无法执行；下次会话在运维时段之外先由 00 指令补做第 6~8 步

## 仍为 nan 的配置项

- `config/universe.toml`：17 个品种的 `limit_pct`（等待第 6 步 P3 实测写入）
- `config/costs.toml`：17 个品种的 `open_fee` / `close_fee` / `close_today_fee` / `broker_margin_rate`（使用者填写，B-FEE）

## 下一步

0-总控：下次会话（避开 18:55–19:35）先补做 00 第 6~8 步（实测、快照、留出集），然后继续任务 1 的 c4–c6；
之后按 build 顺序推进任务 2（风控与组合）。

## 使用者本人要做的事

1. 按期货公司费率填写 `config/costs.toml` 的 `open_fee` / `close_fee` / `close_today_fee` / `broker_margin_rate`，以及
   `config/settings.toml` 的 `roll.broker_extra_days`。
2. 下次会话请避开北京时间 18:55–19:35（天勤运维时段），以便补做第 6~8 步。
3. 第 7 步快照完成后，把 `future/data/raw/` 另行备份（免费接口只能取最近 8000 根）。
