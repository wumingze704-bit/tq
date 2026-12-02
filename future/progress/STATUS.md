stage: research

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 环境

- 解释器：future\.venv\Scripts\python.exe（Python 3.11.9）
- TqSdk 3.10.6，module_path = future\.venv\Lib\site-packages\tqsdk\__init__.py（check_environment.py status=ready）
- git 仓库根：本仓库（沿用），分支 develop，remote origin https://github.com/wumingze704-bit/tq.git

## 任务状态

| 任务 | 状态 | 检查项 |
| --- | --- | --- |
| 1 基础与数据层 | done | c1–c7 全部 pass |
| 2 风控与组合 | done | c1–c4 pass |
| 3 回测引擎 | done | c1–c6 全部 pass |
| 5 实盘工程与本地模拟 | pending | 进入 paper 阶段后执行 |

## 研究进展（截至 2026-12-02，会话 4）

| 轮次 | 状态 | 预登记 | 试验 | 关键数字（样本外，基准成本） |
| --- | --- | --- | --- | --- |
| R-A 策略 A | failed | 4406218 | 6 | PF 0.380（压力 0.323）、盈亏比 0.488、16 笔 |
| R-B 策略 B | failed | e6f94b1 | 3 | PF 0.9533（压力 0.7105）、盈亏比 1.6947、25 笔、最大回撤 2.67% |
| R-C 策略 C | failed | 6e6aa58 | 3 | PF 1.2441（压力 0.9854）、盈亏比 1.0886、45 笔、最大回撤 8.07% |
| R-D 策略 D | pending | — | 0 | 已实现、未预登记 |
| R-P 组合 | pending | — | 0 | 需先有 passed/conditional 策略；冻结前需 B-FEE |
| R-H 留出集 | pending | — | 0 | 一次性，未使用（`holdout.used = false`） |

- 试验：`trials_used = 12 / 40`（R-A 6、R-B 3、R-C 3）；单策略/变体上限为 `trial_budget − 5 = 35`。
- 三个策略轮次均因主门槛（压力 PF、盈亏比、笔数）判 failed，未调参补救，未设变体。

## 本轮缺陷与修复

- **D-17 CLOSED（5121438）**：策略 B 的「每段趋势入场计数」在 `Regime` 经 `FLAT` 中断时未清零（设计 §5.4 第 6 条），
  复现测试 `tests/test_strategy_b.py::test_entries_reset_when_regime_leaves_trend`；在 R-B 正式运行前修复。
- **D-18 CLOSED（d3fdc53）**：`--scale selected` 时 `--perturb` 作用到配置默认尺度块（未被使用），参数平原诊断失效。
  新增 `perturbation_scales()` 与 2 个回归测试；R-A（8 项）与 R-B（全部 9 项）诊断已重跑，
  R-A 参数平原更正为「30.47% 不通过」，R-A 判定仍为 failed。

## 数据快照与留出集

- 快照：`data/raw/20261201`（1041 个文件、SHA256 全一致）；本地库 `data/kline`（503 个 1H 合约文件）
- 研究末端：`research_end = 2026-05-29`；留出集 2026-06-01 ~ 2026-12-01，**未使用**

## blockers

- B-FEE（owner=user，**open**）：`config/costs.toml` 现为 2026-12-01 行情实测占位值（DC-07），
  期货公司实际费率须由使用者开户后替换；R-P 冻结候选前必须完成。

## 下一步

- 剩余研究轮次：R-D（batch 3，需预登记）→ R-P（batch 4）→ R-H（batch 5）。
- 由于 R-A/R-B/R-C 均 failed，R-P 的「无 passed/conditional 策略 ⇒ R-P 与 R-H 记 exhausted」条件尚未触发
  （R-D 尚未运行）；R-D 结束后按 4 号指令第四节判定。
- 待补：R-B、R-C 的 TqBacktest 交叉验证（本会话处于 K12 运维时段未联网）。

## 使用者本人要做的事

1. 开户后把 `config/costs.toml` 的占位费率替换为期货公司实际费率（当前为行情实测占位，见 DC-07）。
2. 备份 `future/data/raw/`（免费接口只能取最近 8000 根，过期数据无法重新获取）。

