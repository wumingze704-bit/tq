# 一次性准备进度（future/plan/00-准备-只发一次）

> 第 5 步建立 ledger.json 后，本文件内容并入 ledger.setup_steps 与 log.md，然后删除。

## 步骤状态

| 步 | 内容 | 状态 | 结果 |
| --- | --- | --- | --- |
| 1 | 环境 | done | Python 3.11.9 / TqSdk 3.10.6 / module_path 指向 future\.venv\Lib\site-packages\tqsdk |
| 2 | git 与留档快照 | done | 仓库根 = 本仓库（沿用），分支 develop，remote origin；快照提交 5b354c3 |
| 3 | 提取旧实测并删除旧文件 | pending | |
| 4 | 工程骨架与配置 | done | cta/、backtest/、scripts/、tests/、config/ 四份配置、.env.example；pytest 1 passed |
| 5 | 进度系统与自检脚本 | pending | |
| 6 | TqSdk 免费版实测 | pending | |
| 7 | 原始数据快照 | pending | |
| 8 | 划定留出集 | pending | |
| 9 | 收尾 | pending | |

## 第 1 步 环境记录

| 项 | 值 |
| --- | --- |
| 解释器 | C:\Users\32837\Desktop\tqsdk-python-master\tqsdk-python-master\future\.venv\Scripts\python.exe |
| 建立用解释器 | C:\Users\32837\AppData\Local\Programs\Python\Python311\python.exe（`py -3.11`，3.11.9） |
| Python | 3.11.9 |
| tqsdk | 3.10.6 |
| module_path | C:\Users\32837\Desktop\tqsdk-python-master\tqsdk-python-master\future\.venv\Lib\site-packages\tqsdk\__init__.py |
| pandas | 3.0.6 |
| numpy | 2.4.6 |
| check_environment.py | status=ready，tqsdk_version=3.10.6，in_virtualenv=true |
| pip 安装 | 一次成功（exit=0，Start-Process + Wait-Process 限时 900 秒，未超时） |
