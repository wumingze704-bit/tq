stage: research

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 当前状态

第二代，**research 阶段**（build 已完成并提交）：

- S-准备 已完成（第 6 步全市场品种发现、第 7 步全市场原始快照、第 8 步留出集）。
- 任务 1（基础与数据层）c1~c11 全 pass，done。
- 任务 2（风控与组合）c1~c9 全 pass，done。
- 任务 3（回测引擎）c1~c11 全 pass，done。
- 任务 4（策略实现 A、B、C、D、E、G、I、K）c1~c6 全 pass，**done**（c5 真实数据行为检查：8 个策略 sanity 均 WARN、无 FAIL，TRIGGERED 1298~15904）。
- 任务 5（实盘工程与本地模拟）pending：paper 阶段执行。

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
| 2 风控与组合 | done | c1~c9 全 pass |
| 3 回测引擎 | done | c1~c11 全 pass |
| 4 策略实现 | done | c1~c6 全 pass（含 8 个策略真实数据诊断） |
| 5 实盘工程与本地模拟 | pending | research 阶段只做离线填充；paper 阶段完成 |

## 品种与数据

- 品种发现（P11，2026-12-03）：permitted_exchanges 共 77 个品种，`config/universe.toml` 已生成全部 `[products.*]`。
- 原始快照：data/raw/20261201、data/raw/20261203；17 个基准品种，SHA256 全一致。
- 研究区间：research_start = 20180116，research_end = 20260529；留出集 20260601–20261201（未使用）。
- 全市场 77 个主连品种中只有 LR（晚籼稻）缺少可用的保证金快照，交易池规则 2 会把它判为 EXCLUDED。

## 复核基线（2026-12-05）

- pytest：496 passed（guard_run 900 s，46.40 s；无 xfail、无 xpass）。
- check_rules：违规 0 / PENDING 0 / 警告 0。
- verify_progress：V1~V23 全 PASS，FAILURES 0。

## 待办与 blocker

- **研究闸门**：audit 尚未执行（verdict = none）。开始任何研究运行前必须由使用者发送 `00-排查-独立安全审查.txt`，
  结论为 PASS 且决策代码在审查后未变更才能进入 R-A。
- blockers：无 owner=ai 的开放项；凭据（TQ_AUTH_USER / TQ_AUTH_PASSWORD）由使用者维护。
