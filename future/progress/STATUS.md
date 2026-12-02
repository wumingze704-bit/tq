stage: closed

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 结论

**无可上线候选**（`progress/CONCLUSION.md`）。R-A / R-B / R-C / R-D 均为 failed；
R-P（组合）与 R-H（留出集）记 exhausted；留出集从未读取。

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
| 5 实盘工程与本地模拟 | pending | 未进入 paper 阶段 |

## 研究进展（2026-12-02 收官）

| 轮次 | 状态 | 预登记 | 试验 | 关键数字（样本外，基准成本） |
| --- | --- | --- | --- | --- |
| R-A 策略 A | failed | 4406218 | 6 | PF 0.380（压力 0.323）、盈亏比 0.488、16 笔 |
| R-B 策略 B | failed | e6f94b1 | 3 | PF 0.9533（压力 0.7105）、盈亏比 1.6947、25 笔 |
| R-C 策略 C | failed | 6e6aa58 | 3 | PF 1.2441（压力 0.9854）、盈亏比 1.0886、45 笔 |
| R-D 策略 D | failed | ab6a3bb | 3 | PF 0.2277（压力 0.1632）、盈亏比 1.0246、胜率 18.18%、11 笔 |
| R-P 组合 | exhausted | — | 0 | 无 passed/conditional 策略 |
| R-H 留出集 | exhausted | — | 0 | 留出集未使用（标记为不可再用） |

- 试验：`trials_used = 15 / 40`。
- 最接近通过：R-C（压力 PF 0.9854、盈亏比 1.0886、45 笔，三项未达门槛）。

## 缺陷与修复（本次会话）

- **D-19 CLOSED（87ad6ff）**：策略 D 的 ARMED 经过根数按滑窗内下标计算，回测永不触发（信号 0 个）；
  改为按 K 线序号计数并新增回归测试。
- **D-20 CLOSED（87ad6ff）**：`--perturb rsi_long` 未联动空头阈值，参数平原诊断失真。
- **D-21 CLOSED（87ad6ff）**：补策略 B、D 的平移不变性测试（B 的判定不受影响）。

## 数据快照与留出集

- 快照：`data/raw/20261201`（1041 个文件、SHA256 全一致）；本地库 `data/kline`（503 个 1H 合约文件）
- 研究末端：`research_end = 2026-05-29`；留出集 2026-06-01 ~ 2026-12-01，**从未读取**

## blockers

- B-FEE（owner=user，**open**）：`config/costs.toml` 为 2026-12-01 行情实测占位值（DC-07），
  期货公司实际费率仍未填写；项目已关闭，重新研究或上线前必须完成。

## 下一步

- 本项目已按 4 号指令第七节收尾（stage=closed）。若继续，需要使用者决定新的研究方向或新的数据快照。
- 研究记录：`progress/CONCLUSION.md`、`progress/rounds/R-*.md`、`progress/probe/R-*_diag_*.json`。

## 使用者本人要做的事

1. 备份 `future/data/raw/`（免费接口只能取最近 8000 根，过期数据无法重新获取）。
2. 若要再启动研究或上线：开户后把 `config/costs.toml` 的占位费率替换为期货公司实际费率（B-FEE）。
3. 若决定放弃本项目：保持 `stage: closed` 即可，无需其他操作。
