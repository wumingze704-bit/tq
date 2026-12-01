stage: setup

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 环境

- 解释器：future\.venv\Scripts\python.exe（Python 3.11.9，由 py -3.11 建立）
- TqSdk 3.10.6，module_path = future\.venv\Lib\site-packages\tqsdk\__init__.py
- pandas 3.0.6 / numpy 2.4.6
- git 仓库根：本仓库（沿用），分支 develop，remote origin

## 准备步骤

| 步 | 状态 |
| --- | --- |
| 1 环境 | done |
| 2 git 与留档快照 | done（快照提交 5b354c3） |
| 3 提取旧实测并删除旧文件 | done |
| 4 工程骨架与配置 | done |
| 5 进度系统与自检脚本 | done |
| 6 TqSdk 免费版实测 | pending |
| 7 原始数据快照 | pending |
| 8 划定留出集 | pending |
| 9 收尾 | pending |

## 删除清单（旧文件均在 5b354c3 留档）

future/future.md、future/design-review.md、future/conftest.py（旧）、future/docs/、future/cnfut/、
future/scripts/、future/tests/、future/artifacts/、future/probe_*.json、future/probe_result_*.json。

## 仍为 nan 的配置项

- config/universe.toml：17 个品种的 limit_pct（第 6 步实测写入）
- config/costs.toml：17 个品种的 open_fee / close_fee / close_today_fee / broker_margin_rate（使用者填写）

## blockers

无。

## 下一步

0-总控：本指令第 5~9 步完成后推进 build 阶段离线工作（任务 1 基础与数据层）。
