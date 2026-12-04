stage: build

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 当前状态

第二代，build 阶段：S-准备 已完成（第 6 步全市场品种发现、第 7 步全市场原始快照、第 8 步留出集）；
任务 1（基础与数据层）11 项检查全 pass，done；
任务 2（风控与组合）c1~c9 全 pass，done（2026-12-04 完成第二代改写）；
任务 3（回测引擎）c1~c8 pass，进行中（c8 = 第二代撮合补充：换月 gap 换算、开盘贴板放弃、
封板 2 跳容差、阶梯止损撮合、盯市先于仲裁、可疑跳变当日禁止开仓）。
下一个可做项：任务 3 c9（影子账本与恢复路径）、c10（sanity.py 与 metrics 新字段）、c11（真实数据行为检查）。
唯一可信状态见 `progress/ledger.json`。

## 环境

- 解释器：future\.venv\Scripts\python.exe（Python 3.11.9）
- TqSdk 3.10.6；module_path = future\.venv\Lib\site-packages\tqsdk\__init__.py
- git 仓库根：本仓库（沿用），分支 develop，remote origin https://github.com/wumingze704-bit/tq.git，
  另有兜底镜像 remote `tokyo-mirror` = tokyo:~/backup/future.git

## 任务状态

| 任务 | 状态 | 说明 |
| --- | --- | --- |
| 1 基础与数据层 | done | c1~c11 全 pass |
| 2 风控与组合 | done | c1~c9 全 pass（第二代 c5~c9：Universe / RiskEngine / StopManager / AccountGuard / Portfolio） |
| 3 回测引擎 | in_progress | c1~c8 pass；c9~c11 pending（影子账本、sanity、真实数据检查） |
| 4 策略实现 | pending | 第二代新增任务 |
| 5 实盘工程与本地模拟 | pending | c1~c5 pending |

## 品种与数据

- 品种发现（P11，2026-12-03）：permitted_exchanges 共 77 个品种，`config/universe.toml` 已生成全部 `[products.*]`。
- 原始快照：data/raw/20261201、data/raw/20261203；17 个基准品种，SHA256 全一致。
- 研究区间：research_start = 20180116，research_end = 20260529；留出集 20260601–20261201（未使用）。

## 复核基线（2026-12-05）

- pytest：409 passed / 12 xpassed（无 xfail；xpass 为 c8 待改写的 test_sim_broker 项）。
- check_rules：违规 0 / PENDING 0 / 警告 0（R18 已通过）。
- verify_progress：FAILURES 0（pending_checks 8 项，owner_check = c8）。

## 待办与 blocker

- 研究闸门：audit 尚未执行（verdict = none）；开始研究前需由使用者发送 `00-排查-独立安全审查.txt`。
- blockers：无 owner=ai 的开放项；凭据（TQ_AUTH_USER / TQ_AUTH_PASSWORD）由使用者维护。
