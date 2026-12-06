stage: research

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 当前状态

第二代，**research 阶段**（build 已完成）：任务 1~4 全部 done；任务 5（实盘工程与本地模拟）in_progress，
research 阶段只做不依赖凭据与候选的离线填充（已交付状态持久化、告警、人工控制、订单执行与换月、TqSdk 适配层、
日报周报、守护与部署脚本、Dockerfile / docker-compose）。

R-A 的正式 Walk-Forward 在 2026-12-06 23:36:38 启动后于 23:45 中止（`r_a_wf_1206d`，PID 35524 进程树按 K14 结束）：
复核时发现 D-65（wf 的 S7 缓存键口径不一致，任何 wf 的 sanity 都会 FAIL），已修复并全绿复核。
中止的作业无 `metrics.json`/`sanity.json` → 不计试验，R-A 仍未判定。

## 环境

- 解释器：`future\.venv\Scripts\python.exe`（Python 3.11.9）；TqSdk 3.10.6
- git 仓库根：本仓库；分支 develop；remote origin 与 tokyo-mirror

## 任务状态

| 任务 | 状态 | 说明 |
| --- | --- | --- |
| 1 基础与数据层 | done | c1~c11 全 pass |
| 2 风控与组合 | done | c1~c9 全 pass |
| 3 回测引擎 | done | c1~c11 全 pass |
| 4 策略实现 | done | c1~c6 全 pass；8 个策略真实数据诊断 WARN、无 FAIL |
| 5 实盘工程与本地模拟 | in_progress | c1 pass；已交付 `cta/state.py`、`cta/alert.py`、`cta/control.py`、`scripts/ctl.py`、`cta/execution.py`、`cta/broker/tq.py`、`cta/report.py`、`scripts/supervise.py`、`scripts/healthcheck.py`、`scripts/export_journal.py`、`Dockerfile`、`docker-compose.yml` 及测试；c2/c4/c5 待 `cta/app.py`，c3 待 paper 阶段 |

## 研究轮次

- R-A（策略 A）：in_progress，预登记 `7464149`；正式 wf 首次启动后因 D-65 中止（不计试验），待重新审查后重跑
- R-B（策略 B）：pending，预登记 `e42c67b`（预期笔数 2436）
- R-G（策略 G）：pending，预登记 `d28f9c4`（预期笔数 3747）
- R-C、R-I、R-E（批次 2）、R-D、R-K（批次 3）、R-P、R-H：pending
- `trials_used` = 27 / `trial_budget` = 100（第一代归档的作废运行同样计次；本次中止的 wf 无结果、不计试验）

## 研究闸门与 blocker

- `ledger.audit.verdict = PASS`（`audit.head = 1811f0c`），但 **D-65 修复触及决策范围（`backtest/`）→ 闸门已失效**，
  必须重新发送 `00-排查-独立安全审查.txt` 取得 PASS 后才能重跑 R-A（blocker `B-AUDIT-D65`，owner=user）
- blockers：`B-AUDIT-D65` open；其余（B-SNAP、B-FEE、B-AUDIT、B-PERF）closed

## 数据

- 原始快照：`data/raw/20261201`、`data/raw/20261203`（17 个基准品种，SHA256 一致）
- 研究区间：20180116–20260529；留出集 20260601–20261201（未使用）
- 全市场候选 77 个主连品种；交易池规则 2 使部分品种 EXCLUDED

## 复核基线（2026-12-06 23:52，D-65 修复后）

- `pytest tests -q`：**642 passed**（204.20 s，经 `job.py`；须带 `PYTHONUTF8=1` 与 `PYTHONIOENCODING=utf-8`，含新增 3 项）
- `check_rules.py`：违规 0 / PENDING 0 / 警告 0
- `verify_progress.py`：V1~V23 全部 PASS，FAILURES 0
- `audit`：**已过期**（`head = 1811f0c`；D-65 修复在 `backtest/` 内，需重新审查）
- `last_green_commit` 见 ledger.json

## 待办

- 请先发 `00-排查-独立安全审查.txt`；取得 PASS 后重跑 R-A 正式 wf
  （**运行期间不得提交任何代码**：缓存键含提交号，设计 §7.10 P12）。
- R-A 完成后：读 `runs/R-A/<新目录>/` 的 `sanity.json` / `meta.json` / `metrics.json`，写入 ledger.runs
  （gen=2、trials=3），再按 4 号指令第 3 步第 2) 项做诊断，最后按设计 §7.5 判定。
- 之后按队列处理 R-B、R-G、批次 2/3、R-P、R-H。
- 任务 5 下一模块：`cta/app.py`（启动参数、`--frozen` 与 SHA256SUMS 校验、CANDIDATE conditional、主循环与日终调度），
  随后 `test_app_clock`、`test_app_args`、`test_replay_parity`。
