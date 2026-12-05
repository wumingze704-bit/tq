stage: research

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 当前状态

第二代，**research 阶段**（build 已完成）：任务 1~4 全部 done；任务 5（实盘工程与本地模拟）pending，
research 阶段只做离线填充，paper 阶段完成。

## 环境

- 解释器：future\.venv\Scripts\python.exe（Python 3.11.9）；TqSdk 3.10.6
- git 仓库根：本仓库（沿用），分支 develop，remote origin 与 tokyo-mirror

## 任务状态

| 任务 | 状态 | 说明 |
| --- | --- | --- |
| 1 基础与数据层 | done | c1~c11 全 pass |
| 2 风控与组合 | done | c1~c9 全 pass |
| 3 回测引擎 | done | c1~c11 全 pass |
| 4 策略实现 | done | c1~c6 全 pass（8 个策略真实数据诊断 WARN、无 FAIL） |
| 5 实盘工程与本地模拟 | pending | research 阶段只做离线填充；paper 阶段完成 |

## 研究轮次

10 个轮次全部 pending（R-A、R-B、R-G、R-C、R-I、R-E、R-D、R-K、R-P、R-H），
trials_used = 27 / trial_budget = 100（27 次来自第一代归档，作废运行同样计入）。

## 研究闸门与 blocker

- 2026-12-05 审查结论 PASS（audit.head = d7fba0c），但**决策代码在审查后有变更**：
  D-53（scripts/diag_summary.py，诊断工具）、D-54（backtest/run.py 运行目录原子分配）。
- **B-AUDIT（owner=user，open）**：R-A 的正式 Walk-Forward 运行与轮次判定前，须重新发送
  `00-排查-独立安全审查.txt` 并取得 PASS。

## 数据

- 原始快照：data/raw/20261201、data/raw/20261203（17 个基准品种 SHA256 一致）
- 研究区间：20180116–20260529；留出集 20260601–20261201（未使用）
- 全市场 77 个主连品种；仅 LR 缺保证金快照，交易池规则 2 判 EXCLUDED

## 复核基线（2026-12-05 本会话）

- pytest：520 passed（guard_run 900 s）；check_rules：违规 0 / PENDING 0 / 警告 0；verify_progress：FAILURES 0
- 趋势年/震荡年分类：progress/probe/regime_breadth.json（2018/2019/2020/2023/2025 趋势年，
  2021/2022/2024/2026 震荡年；用全候选品种宽度近似 ACTIVE 池，P15）

## 待办

- 重新审查（00 指令）→ PASS 后写 R-A 预登记并运行 R-A wf
- 诊断信号计数已按当前代码重跑并保存在 runs/diag/ 与 progress/probe/
