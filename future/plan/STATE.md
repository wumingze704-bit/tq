# STATE：迭代状态与路线图（**摘要**，权威状态见 `docs/research/ledger.yaml`）

> 驱动方式：把 `future/plan/0-自动调度-每次发这个.txt` 全文发给 AI 即可，它会自己判断下一步。
> 本文件只做人类可读的摘要；机器判断一律读 ledger.yaml。

> 更新时间：2026-11-27 ｜ 阶段：**S0 研究期**（未选策略、未冻结、未实盘）｜ trials_used：**15 / 50** ｜ 受阻：**B3（D7/D8/D9 回测口径缺陷）**


## 1. 现在在哪

- 设计书：`future/future.md`（参考，不作硬约束）
- 评审：`future/design-review.md`（22+3 项，含 P0 级口径错误已修）
- 实测回填：`future/docs/research/SETUP_DONE.md`
- 预登记与结果：`future/docs/research/R0.md`、`R1.md`、`R2.md`、`R3.md`
- 工程：`future/cnfut/`（config / data.rolling_contract / data.quality / data.fetch / data.contracts /
  backtest.engine / backtest.metrics / backtest.diagnosis）
  脚本：`future/scripts/{probe_tqsdk,pull_data,backfill_history,data_health,research_core,r3_decompose}.py`；测试 **48 项全绿**

## 2. 已确认的硬事实（不要重复验证）

| 事实 | 数值/结论 |
| --- | --- |
| 环境 | Python 3.11.9 + TqSdk 3.10.6（不升级） |
| 交易日历 | 2003-01-01 ~ 2027-12-31；无 `has_night` 字段 |
| 日线 datetime | **交易日 00:00**（夜盘含在同根内）；序列左端有 `datetime=0` 占位行必须过滤 |
| 无成交日 | 返回整行：`close=NaN`、`volume=0`、`close_oi` 有值 |
| K 线上限 | 每序列 10000 根 |
| 已知偏差 | SHFE/DCE 老合约不在 `query_quotes` 列表里，但**直接按代码请求可取**（R-25，R2 已回填） |
| 限频 | 同一会话累计订阅变多后请求会退化到 85s 超时（新会话 0.2s）→ 取数脚本**每 20 个合约换一个会话** |
| 当前数据 | 15 品种 / 826 合约 / 162,370 根；13 品种起 2017-09-01，eg 2018-12-10、SA 2019-12-06（上市日） |

## 3. 当前结论（截至 R3）

- 判据：Rank IC 的 Newey-West **t ≥ 2** + 年化为正且 bootstrap 95% 下限 > 0 + 回撤 ≤ 30% + cost2x 年化为正（预登记，不得改）。
- 15 次试验全不通过；R3 是诊断轮（0 试验）：**信号普遍但不强**（combined 6 年 5 年 IC 为正，无单年 t≥2），
  **收益几乎全部来自多头腿**（多头 z t=3.08、净额占 93.1%；空头 z t=−1.58、净额 −6.9%）。
- **R2 的 +2.14%/年 是引擎估值缺陷 D7 的产物**：6 个持仓在换月时卡死、按开仓价盯市，真实权益 18,423.40
  （年化约 **−1.35%**）。判定仍为 failed，但"差一点"的说法作废。
- 因此：**不选策略、不冻结**；下一步不是扩品种（R4），而是先修 B3（D7/D8/D9）。


## 4. ROADMAP（顺序固定；完成一项就回写状态）

| 编号 | 任务 | 验收标准 | 状态 |
| --- | --- | --- | --- |
| P1 | 补齐 SHFE/DCE 的 2017-2019 历史：按品种挂牌月份**生成合约代码**直接取日线（不依赖 `query_quotes` 列表） | 15 品种最早数据 ≤ 2017-10-31；在 SETUP_DONE 记录 | **DONE**（R2：7/8 SHFE+DCE 品种到 2017-09-01；eg 2018-12-10、SA 2019-12-06 受上市日限制，记 B2） |
| P2 | 年度 IC 分解（`combined` / `carry_only`） | 输出逐年 Rank IC 与 t，判断是否只在个别年份有效 | **NEXT**（ledger R3，纯诊断、不计试验） |
| P3 | 多空腿分解：`long_only` / `short_only` 的 IC 与收益，区分 carry alpha 与商品 beta | 表格 + 结论 | 待做 |
| P4 | 品种扩到 ≥20（能入池即加，含 INE/GFEX 视权限） | 池子 ≥20 且截面 IC 重算 | 待做 |
| P5 | 若某候选 IC t ≥ 2：冻结配置 → 最终检验窗口（2024-07-01~2026-09-30）**只跑一次** | 结论写入 docs/research/ | 条件触发 |
| P6 | 若 P1-P4 后仍不达标：写"无可验证 edge"的最终结论，停止调参 | 结论文档 + 汇报 | 条件触发 |

## 5. NEXT（下一轮直接做这个）

**先修 B3（review_log D7/D8/D9），再谈 R4。** 顺序：

1. **D7 引擎**：`_settle` 用该合约最后一个可得收盘价盯市；`_roll` 在旧合约当日无 bar 时
   按"最后一个可得收盘"平旧仓再开新仓；执行 `portfolio.max_positions`。每项配 1 个单测
   （每个都能在现实现上失败）。修完重跑受影响的 R2 配置（**另开预登记**，属于口径修正后的新一次运行）。
2. **D8 数据**：按各合约真实 `limit_date` 回填 177 个被截断的尾部区间（不再用固定 `--end 2019-09-30`），
   重跑 `scripts/data_health.py`，C1~C4 全通过才允许重跑回测。
3. **D9 CZCE `limit_date`**：按真实到期日重算，消除 3 位年份码撞码。
4. 之后才轮到 **R4（品种扩到 ≥20）**：R3 已证明信号在多头上有效、空头上无效，
   R4 的价值只在"扩大截面提高 IC 检验功效"，且必须与"只做多的版本"一起比较。
5. R3 的结论已确认：**不要再在空头腿上花试验预算**，除非 D7/D8 修好后空头腿的 z t 转正。


## 6. 已知坑（省时间用）

- 跑 TqSdk 前先 `$env:TQ_AUTH_USER=[Environment]::GetEnvironmentVariable('TQ_AUTH_USER','User')`（同理 PASSWORD），
  否则新 shell 读不到 `setx` 写入的变量。
- 下载脚本会写 `bars_all.parquet`，**不要并发跑两个 pull_data**。
- 卡住的 python 进程要清掉：`Get-Process python | Stop-Process -Force`，否则连接配额被占满、新请求全部超时。
- `--tag=` 要用等号形式，否则 argparse 会把 `-xxx` 当选项。
- 引擎口径：`[R-01] 风险用 3ATR`（`risk_atr_k=3.0`）、`[R-04] 现金流式权益`。
