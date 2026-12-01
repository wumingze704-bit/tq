stage: build

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 环境

- 解释器：future\.venv\Scripts\python.exe（Python 3.11.9，由 py -3.11 建立）
- TqSdk 3.10.6，module_path = future\.venv\Lib\site-packages\tqsdk\__init__.py（check_environment.py status=ready）
- pandas 3.0.6 / numpy 2.4.6
- git 仓库根：本仓库（沿用），分支 develop，remote origin https://github.com/wumingze704-bit/tq.git

## 准备步骤

| 步 | 状态 |
| --- | --- |
| 1 环境 | done |
| 2 git 与留档快照 | done（快照提交 5b354c3） |
| 3 提取旧实测并删除旧文件 | done |
| 4 工程骨架与配置 | done |
| 5 进度系统与自检脚本 | done |
| 6 TqSdk 免费版实测 | deferred（19:06 处于天勤运维时段 18:55–19:35，未联网） |
| 7 原始数据快照 | deferred（同上） |
| 8 划定留出集 | deferred（依赖第 7 步） |
| 9 收尾 | done（last_green_commit 7551374） |

## 删除清单（旧文件均在 5b354c3 留档）

future/future.md、future/design-review.md、future/conftest.py（旧）、future/docs/、future/cnfut/、
future/scripts/、future/tests/、future/artifacts/、future/probe_*.json、future/probe_result_*.json。

## 实测摘要（第 6 步，未执行）

| 项 | 结果 |
| --- | --- |
| P1 主连 1H（10 品种，8000 根） | 未执行（deferred） |
| P2 主连 1D（10 品种） | 未执行（deferred） |
| P3 quote 字段与 limit_pct | 未执行（deferred） |
| P4 query_his_cont_quotes 最大 n | 未执行（deferred） |
| P5 历史合约 1H 可达性 | 未执行（deferred） |
| P6 交易日历 | 未执行（deferred） |
| P7 get_trading_status 权限 | 未执行（deferred） |
| P8 TqBacktest 权限 | 未执行（deferred） |
| P9 TqScenario 保证金试算 | 未执行（deferred） |
| P10 双会话并存 | 未执行（deferred） |

## 数据快照摘要（第 7 步，未执行）

- 品种数 / 合约数 / 1H 起止 / 失败项：均无（快照未开始，data_manifest/ 为空）。
- 留出集（第 8 步）：未划定（snapshot_end、research_end 为空，holdout.used=false）。

## 仍为 nan 的配置项

- config/universe.toml：17 个品种的 limit_pct（第 6 步 P3 实测写入）
- config/costs.toml：17 个品种的 open_fee / close_fee / close_today_fee / broker_margin_rate（使用者填写）

## blockers

无（TQ_AUTH_USER / TQ_AUTH_PASSWORD 已在用户环境变量中可用，未打印、未写入；第 6~8 步仅因运维时段 deferred）。

## 下一步

0-总控：推进 build 阶段离线工作（任务 1 基础与数据层）；在第 6~8 步条件满足时让 00 指令补做复测、快照与留出集。

## 使用者本人要做的事

1. 按期货公司费率填写 config/costs.toml 的 open_fee / close_fee / close_today_fee / broker_margin_rate。
2. 第 7 步快照完成后，把 future/data/raw/ 另行备份（免费接口只能取最近 8000 根，过期无法重新获取）。
3. 下次会话请避开北京时间 18:55–19:35（天勤运维时段），以便补做第 6~8 步。

