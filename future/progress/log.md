# 会话日志（只追加）

## 2026-12-01 准备指令（第 1~5 步）

- 指令：future/plan/00-准备-只发一次.txt（一次性准备），全程未提问、未跑回测、未下单。
- 第 1 步 环境：py -3.11 可用（C:\Users\32837\AppData\Local\Programs\Python\Python311\python.exe，3.11.9）；
  在 future/ 建 .venv；写 requirements.txt（tqsdk==3.10.6）与 requirements-dev.txt；pip 安装一次成功（限时 900 秒）；
  check_environment.py 输出 status=ready、tqsdk_version=3.10.6、in_virtualenv=true。提交 d605639。
- 第 2 步 git 与快照：future/ 已在仓库中（仓库根 = 本仓库，分支 develop，remote origin），沿用；写 .gitignore；
  旧文件留档提交 5b354c3（future: 准备前快照（旧文件留档））。
- 第 3 步 提取旧实测并删除旧文件：从 docs/research/SETUP_DONE.md、progress_setup.md 摘录 13 条 TqSdk 行为实测事实
  写入 progress/decisions.md（均标注"来源：旧实测，未复测"）；删除 future.md、design-review.md、conftest.py、docs/、
  cnfut/、scripts/、tests/、artifacts/、probe_*.json、probe_result_*.json。提交 b6836ec。
- 第 4 步 工程骨架与配置：按设计 §2.4 建 cta/、backtest/、scripts/、tests/、runs/、frozen/ 与 55 个模块 docstring；
  config/ 四份配置按 00-overview.md §2.5 与 05-backtest-rollout.md §7.2 逐字落地（17 品种、费率与 limit_pct 为 nan）；
  写 conftest.py、pytest.ini、.env.example；pytest 1 passed。提交 b14f79e。
- 第 5 步 进度系统与自检：建 progress/{ledger.json,STATUS.md,log.md,reviews.md,decisions.md,approvals/,probe/,data_manifest/,rounds/}，
  setup_progress.md 内容并入本日志与 ledger.setup_steps 后删除；实现 scripts/verify_progress.py（V1~V18）、
  scripts/check_rules.py（R1~R16）、scripts/guard_run.py、scripts/job.py、scripts/net_preflight.py；新增 4 个测试文件
  （含 guard_run 超时 124、job 超时标记、net_preflight 缺凭据退出码 2）；pytest 35 passed，两个脚本均通过。
## 2026-12-01 准备指令（第 5 步补充）

- V7 的判定调整为"future: 提交不得触及 progress/approvals/ 下的任何内容，但允许 .gitkeep 目录占位"：
  第 5 步提交 0cacdee 为保留 approvals/ 目录带入了 .gitkeep（否则克隆后目录消失、使用者无处放批准文件）。
  真实批准文件（APPROVE_LIVE_*.txt）与其余内容仍由 V7 拦截，tests/test_verify_progress.py 有对应 FAIL 用例。

## 2026-12-01 准备指令（第 9 步收尾）

- 全绿检查（经 guard_run）：pytest 36 passed；scripts/check_rules.py 违规 0 警告 0；scripts/verify_progress.py FAILURES 0。
  last_green_commit = 7551374。
- 凭据：TQ_AUTH_USER / TQ_AUTH_PASSWORD 在用户环境变量中可用（只检测存在性，未读出、未打印、未写入）。
- 时间：北京时间 19:06，落在规则页 K12 的 18:55–19:35 运维时段 → 本会话不执行任何联网步骤，
  第 6 步（TqSdk 实测）、第 7 步（原始快照）、第 8 步（留出集）标 deferred，下次会话自动重试；未记 B-CRED、未记 B-NET。
- ledger：setup_steps 1~5、9 = done，6~8 = deferred；setup_done = true；stage = build。
- 未执行 git push（同一联网时段限制），remote 已记录，下次会话补 push。


