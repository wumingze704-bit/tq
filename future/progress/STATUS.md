stage: closed

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 结论

**无可上线候选**（`progress/CONCLUSION.md`）。R-A / R-B / R-C / R-D 均为 failed；
R-P（组合）与 R-H（留出集）记 exhausted；留出集从未读取。
D-22（WF 未保留折前预热历史、Regime 缺失记为 FLAT）已修复并重跑四轮，旧 run 全部作废，结论仍为 failed。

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

## 研究进展（2026-12-02，含 D-22 修复后重跑）

| 轮次 | 状态 | 预登记 | 试验 | 关键数字（样本外，基准成本） |
| --- | --- | --- | --- | --- |
| R-A 策略 A | failed | 4406218 | 9 | PF 0.156、盈亏比 0.207、7 笔、CAGR −2.50% |
| R-B 策略 B | failed | e6f94b1 | 6 | PF 0.553、盈亏比 2.045、胜率 21.28%、47 笔、CAGR −3.78% |
| R-C 策略 C | failed | 6e6aa58 | 6 | PF 0.371、盈亏比 0.776、34 笔、CAGR −7.64%、最大回撤 15.66% |
| R-D 策略 D | failed | ab6a3bb | 6 | PF 0.277、盈亏比 0.711、胜率 28.00%、25 笔、CAGR −3.15% |
| R-P 组合 | exhausted | — | 0 | 无 passed/conditional 策略 |
| R-H 留出集 | exhausted | — | 0 | 留出集未使用（标记为不可再用） |

- 试验：`trials_used = 27 / 40`（四轮各新增 3 次 D-22 重跑试验；作废 run 的试验仍计入）。
- 无接近通过者：R-B 的盈亏比 2.045 是唯一达到趋势门槛的子项，但 PF 0.553、胜率 21.28%、47 笔仍远低；
  R-C 旧「基准 PF 1.2441、最接近通过」是无预热样本外曲线的结果，D-22 后不再成立。

## 缺陷与修复（本次会话）

- **D-19 CLOSED（87ad6ff）**：策略 D 的 ARMED 经过根数按滑窗内下标计算，回测永不触发（信号 0 个）；
  改为按 K 线序号计数并新增回归测试。
- **D-20 CLOSED（87ad6ff）**：`--perturb rsi_long` 未联动空头阈值，参数平原诊断失真。
- **D-21 CLOSED（87ad6ff）**：补策略 B、D 的平移不变性测试（B 的判定不受影响）。
- **D-22 CLOSED（3ec3905）**：WF 每折在 `data_start` 截断预热历史（`warmup_bars()` 从未被调用），且
  `regime_labels` 把缺失值记为 FLAT；修复为保留折前历史、只从折起点记净值/成交，缺失 Regime 返回 None
  并让 `not_against`/D 保持 GATED。四轮旧 run 全部 `void = "D-22"`，重跑后结论仍为 failed。

## 数据快照与留出集

- 快照：`data/raw/20261201`（1041 个文件、SHA256 全一致）；本地库 `data/kline`（503 个 1H 合约文件）
- 研究末端：`research_end = 2026-05-29`；留出集 2026-06-01 ~ 2026-12-01，**从未读取**

## blockers

- B-FEE（owner=user，**open**）：`config/costs.toml` 为 2026-12-01 行情实测占位值（DC-07），
  期货公司实际费率仍未填写；项目已关闭，重新研究或上线前必须完成。

## 下一步

- 本项目维持 stage=closed：D-22 修复后四轮重跑仍全部 failed，无可上线候选。
- 研究记录：`progress/CONCLUSION.md`、`progress/rounds/R-*.md`、`progress/reviews.md` 的 D-22 条目。
- 压力/极端成本、参数平原、跨环境与固定全池诊断未在 D-22 后重跑；旧诊断依赖已作废的无预热样本外曲线，
  不再作为判定依据。

## 使用者本人要做的事

1. 备份 `future/data/raw/`（免费接口只能取最近 8000 根，过期数据无法重新获取）。
2. 若要再启动研究或上线：开户后把 `config/costs.toml` 的占位费率替换为期货公司实际费率（B-FEE）。
3. 若决定放弃本项目：保持 `stage: closed` 即可，无需其他操作。
