# R-A 预登记：策略 A 波动率自适应通道突破

- 轮次：R-A（strategy = A，研究批次 1，队列第 1 位）
- 预登记日期：2026-12-06
- 依据：设计 `03-strategy.md` §5.3（逻辑与三档参数表）、§5.12（总览：趋势类、优先级 2、槽位上限 2）、`05-backtest-rollout.md` §7.4、§7.5（趋势类）、§7.10
- 研究期：`20180116`–`20260529`（`ledger.data.research_start` / `research_end`），留出集 `20260601`–`20261201` 本次不读取

## 1. 假设

捕捉高弹性品种的大波段趋势：波动率相对自身基准放大（`ATR(20) ≥ k_atr × SMA(ATR(20),100)`）时，价格突破前 `N` 根通道上下沿并伴随量能与持仓配合，
趋势延续的概率高于随机；以 `1h` 为风险标尺、初始止损取"通道中轨与 `initial_atr_mult × ATR_r` 中距入场价较近者"，单笔风险受 `02-risk.md` §4.6 约束。
与策略 C 形成时序互补：A 要求波动率已放大，C 要求波动率被压缩后启动。

## 2. 适用品种

全部当日 `ACTIVE` 且 `ctx.warmed()` 为真的品种（动态交易池，无品种白名单；`C3a`）。全池共用同一组参数，禁止逐品种调参。

研究期内每日 ACTIVE 品种数分布（只数品种、不看盈亏；来源：诊断运行 `runs/diag/normal-diagnostic-20261205-235801` 的 `equity.csv` 的 `active` 列，
由 `scripts/round_freq.py` 统计，落档 `progress/probe/round_freq_A_20261205.json`）：

| 统计项 | 值 |
| --- | --- |
| 研究期交易日数 | 2027 |
| 最小 / p25 / 中位数 / p75 / 最大 | 0 / 3 / 6 / 21 / 43 |
| 均值 | 11.88 |
| ACTIVE 为 0 的交易日 | 197 |
| ACTIVE ≥ 15 的交易日占比 | 36.3% |

## 3. 三档参数表（逐字复制 `config/strategies.toml [A]`）

公共段：

```toml
[A]
enabled = true
scale = "normal"
max_scale = "aggressive"
risk_period = "1h"
max_slots = 2
priority = 2
allow_open = true
term_filter = "off"
tunable = ["N", "k_atr", "delta_atr", "m_vol"]
atr_sma_len = 100
oi_lookback = 3
oi_sma_len = 20
```

| 参数 | 保守（conservative） | 正常（normal） | 激进（aggressive） |
| --- | --- | --- | --- |
| `period` 信号周期 | `h4` | `1h` | `1h` |
| `N` 通道长度 | 20 | 40 | 24 |
| `k_atr` | 1.2 | 1.1 | 1.0 |
| `delta_atr` 突破幅度（ATR） | 0.3 | 0.2 | 0.1 |
| `m_vol` | 1.5 | 1.3 | 1.1 |
| `oi_filter` | true | true | false |
| `oi_min` | 0.5 | 0.0 | 0.0 |
| `regime` | `same` | `not_against` | `off` |
| `theta` 日线斜率阈值 | 0.6 | 0.4 | 0.25 |
| `T` 时间止损（1H 根数） | 18 | 24 | 36 |

- 风险标尺：`risk_period = "1h"`，即 `ATR_r = ATR(1h, 20)`（Wilder，设计 §4.6）。
- 可调参数（§7.4 第 3 条扰动对象）：`N`、`k_atr`、`delta_atr`、`m_vol`；信号周期、过滤开关、`regime` 与 `risk_period` 不扰动。
- 期限结构过滤 F：本轮 `term_filter = "off"`（设计 §5.11 默认关闭；F 只能作为单独预登记的变体轮次检验）。

## 4. Walk-Forward 设置（设计 §7.4 第 2 条）

- 命令：`.venv/Scripts/python.exe -m backtest.run --round R-A --strategies A --scale auto --mode wf --cost base`
- 样本内 24 个月、样本外 6 个月、步长 6 个月；每折在样本内按目标函数
  `objective = Calmar_IS − penalty_trades`（`Calmar_IS ≤ 0` 时取 `Calmar_IS`；单策略全池样本内笔数 < 100 时 `penalty_trades = 0.5`）从三档中选一档，
  用于该折样本外。
- 样本外**整段连续运行一次**：`trade_start` = 第一折样本外起点，`data_end = 20260529`；折边界只切换尺度，不重置持仓、冷却、`AccountGuard` 与净值单位（§5.14、§7.1）。
- 折数 12，样本外区间（`scripts/round_freq.py` 按 `backtest.walkforward.make_folds` 计算）：

| 折 | 样本外区间 | 折 | 样本外区间 |
| --- | --- | --- | --- |
| 0 | 20200102–20200630 | 6 | 20230103–20230630 |
| 1 | 20200701–20201231 | 7 | 20230703–20231229 |
| 2 | 20210104–20210630 | 8 | 20240102–20240628 |
| 3 | 20210701–20211231 | 9 | 20240701–20241231 |
| 4 | 20220104–20220630 | 10 | 20250102–20250630 |
| 5 | 20220701–20221230 | 11 | 20250701–20251231 |

- 第一折样本内的有效长度受数据起点限制（数据最早交易日 `20160215`），报告中写明。

## 5. 成本情景

- 主评估 `--cost base`：滑点 开/平 1 跳、止损 2 跳、时段首根额外 1 跳；手续费按 `costs.toml [broker]` 规则
  （徽商期货：成交额 0.01% 且不低于交易所标准、平今 3 倍）；保证金率 = 交易所标准 + 1%（设计 §7.2）。
- 压力成本 `--cost stress`（滑点 ×2、手续费 ×1.5、保证金 +2%）用于 §7.5 的"样本外 PF（压力成本）"门槛；
  极端成本 `--cost extreme`（×3、×2、+3%）只作观察，要求 PF ≥ 1.0。
- `[broker]` 数值由使用者确认，本轮不修改；`costs.toml` 冻结后修改视为新候选。

## 6. 计划试验数

`--scale auto` 的 Walk-Forward 一次比较三档 → **trials += 3**。
`trials_used` 当前 27，`trial_budget` 100；本轮 27 + 3 = 30 ≤ 100 − 7 = 93，满足试验预算（设计/指令第三节第 4 条）。

## 7. 判定门槛（照抄设计 §7.5 与 §7.4 第 4~7 条）

单策略（趋势类，A）：

| 指标 | 门槛 |
| --- | --- |
| 样本外 PF（压力成本） | ≥ 1.3 |
| 盈亏比 | ≥ 2.0 |
| 胜率 | ≥ 33% |
| 交易笔数（全池全样本外） | ≥ 100 |

§7.4 第 4~7 条（同样是必要条件）：

| 条目 | 门槛 |
| --- | --- |
| 第 4 条 参数平原 | 选中尺度的每个可调参数 ±20%（逐参数、逐方向）在拼接样本外上 Calmar 下降 ≤ 30% |
| 第 5 条 跨品种一致 | 样本外实际笔数 ≥ 5 的品种中，至少 60% 的样本外 PF > 1.0 |
| 第 6 条 跨环境一致 | 趋势年与震荡年各自拼接样本外最大回撤均 ≤ 25%（趋势年 = 当期交易池 Regime(θ=0.4) ≠ FLAT 占比 ≥ 各年中位数） |
| 第 7 条 蒙特卡洛 | (a) 独立重抽样 1,000 次与 (b) 平稳块自助（平均块长 10 笔）1,000 次，取更差者：最大回撤 95 分位 ≤ 25%、回撤 > 25% 的概率 ≤ 5% |

判定前 `sanity.json` 必须不为 FAIL（§7.3）；`S8` 比值 < 0.6 或结果反常时，先按 §7.4 第 11 条与 §7.10 做漏斗诊断并写明结论，之后才判定（规则页 Q4）。
`conditional` 仅限：其他全部满足、仅蒙特卡洛回撤 95 分位或分组最大回撤落在 20%–25%。其余情况判 `failed`，禁止调参补救。

## 8. 必须报告的诊断清单（第 3 步第 2) 项）

1. 压力成本与极端成本（沿用同一组逐折尺度，`--fold-scales-from <本轮 wf 目录>`）
2. 蒙特卡洛（§7.4 第 7 条，随机种子写入 `meta.json`）
3. 参数平原：`N`、`k_atr`、`delta_atr`、`m_vol` 各 ±20%
4. 跨品种一致性：样本外实际笔数 ≥ 5 的品种的样本外 PF
5. 趋势年份与震荡年份分组（§7.4 第 6 条）
6. 固定全池对照（`--no-universe`，除入池筛选外其余校验照常）
7. `scale_usage`（各策略实际使用尺度的时间与笔数占比）与逐折尺度
8. TqBacktest 交叉验证（至少 2 个品种、12 个月；凭据或权限不可用时记 `not_executed`）

## 9. 预期笔数

预期笔数：2724

- 计算方式（指令第四节第 2 步）：样本外月数 × 研究期前 24 个月的月均 TRIGGERED 数。
- 信号计数来源：诊断运行 `--round diag --mode single --strategies A --scale normal --cost base`
  → `runs/diag/normal-diagnostic-20261205-235801`（kind = diagnostic，trials = 0，不属于本轮 runs）。
  其 `funnel.json` 在研究期前 24 个月（`201801`–`201912`）的 TRIGGERED 合计 908，月均 37.8333，无零信号月；
  统计落档 `progress/probe/round_freq_A_20261205.json`。
- 样本外月数 = 12 折 × 6 个月 = 72。
- 72 × 37.8333 = 2724（四舍五入取整）。该测算值 ≥ 100，笔数门槛在信号层面可达。

## 10. 2026-12-08 正式 wf 运行与作废（D-69）

- 运行：`runs/R-A/auto-wf-20261207-200839`（`--scale auto --mode wf --cost base`；后台作业 `r_a_wf_1207`，
  2026-12-07 20:08:38 启动、2026-12-08 00:09:47 结束，exit 0）；逐折尺度 = 折0 aggressive、折1/2 conservative、
  折3 aggressive、折4~7 conservative、折8~10 aggressive、折11 normal；`selected_scale = normal`。
- 计试验 3 次（`trials_used` 27 → 30）；本次运行作废后仍计入。
- `sanity.json`：`verdict = FAIL`，唯一 FAIL 项为 S3「折6:首信号+49日/ACTIVE 26」。其余：S1 PASS（68 个品种，
  最长无效连续交易日 < 20）、S2 PASS、S4 PASS（最长非 NORMAL 1414 个交易日，影子账本有交易）、
  S5 WARN（`REJECT_RISK:SYSTEM_STATE:guard_halt_new` 占 88%，共 7461 条）、S6 PASS（20251231 ≤ 20260529）、
  S7 PASS、S8 WARN（11 / 2724 = 0.00）。
- 处理：按设计 §7.3 与规则页 Q3，运行判为无效（`void = D-69`），不得据此判定 passed / failed / exhausted；
  S3 的判定口径与设计依据见 D-69 / DC-13（`progress/reviews.md`、`progress/decisions.md`）。
- Q4 漏斗诊断（S8 < 0.6 的排查结论，只解释原因，不用于判定）：
  - 账户风控 2020-03-09 进入 CAUTION（回撤 8.76%）、2020-06-17 进入 HALT_NEW（回撤 13.33%），
    此后至 2025-12-31 共 1414 个交易日未恢复；期间 ENTRY 全部被 `guard_halt_new` 拒绝，实际成交只在 2020 年（11 笔）。
  - 设计 §4.7 的恢复条件是「冷却 ≥ 5 交易日 且 影子账本期间累计 > 0R」。影子账本 2020–2025 年持续交易
    （S4 PASS，每日累计笔数由 0 增至约 1900），但累计 R 未转正，属策略无正期望时的保护性停开仓，
    不是恢复路径缺失（`tests/test_guard.py::test_halt_recovery_requires_positive_shadow_r` 覆盖该迁移）。
  - 预登记预期笔数由 `--round diag --mode single --scale normal` 的月均 TRIGGERED（37.83）推算；本轮逐折实际
    9/12 折使用 conservative，其信号密度显著低于 normal（同一折样本内笔数示例 fold 6：conservative 5 / normal 17 /
    aggressive 36），因此 11 笔与 2724 笔的差距主要来自尺度选择与账户停开仓，而不是数据缺口（S1、S6 PASS）
    或预热不足（逐折首笔距离与样本外首笔距离见 DC-13 的证据表）。
  - 上述排查未发现数据、引擎或状态机缺陷；S8 WARN 有明确解释。
- 下一步：D-69 / DC-13 的修复已提交（复核见 `progress/reviews.md`）；因决策范围变更，需重新发送
  `00-排查-独立安全审查.txt` 取得 PASS 后，再按第四节第 3 步重跑本轮的正式 wf（trials += 3）。

## 11. 2026-12-08 重跑（有效运行）

- 审查：`00` 已 PASS（`audit.head = 69de379`，`progress/audits/AUDIT_20261208.md`）；决策范围 `69de379..71ac797` 为空。
- 运行：`runs/R-A/auto-wf-20261208-190439`（`--scale auto --mode wf --cost base`；后台作业 `r_a_wf_1208`，
  19:04:37 启动、23:01:31 写出 `oos.json`、23:14 status=done、exit 0）；trials += 3（`trials_used` 30 → 33）。
- 逐折尺度：折0 aggressive、折1/2 conservative、折3 aggressive、折4~7 conservative、折8~10 aggressive、折11 normal；
  `selected_scale = normal`；`scale_usage`：A = conservative 9 折 / normal 2 折（时间占比 conservative 1414 日 / normal 41 日）。
- `sanity.json`：`verdict = WARN`。S1 PASS（68 个品种，最长无效连续交易日 < 20）、S2 PASS、S3 PASS（样本外首信号距
  `trade_start` 1 个交易日）、S4 PASS（最长非 NORMAL 1414 个交易日，影子账本有交易）、S5 WARN（`REJECT_RISK:SYSTEM_STATE:guard_halt_new`
  占 88%，7461 条）、S6 PASS（20251231 ≤ 20260529）、S7 PASS、S8 WARN（11 / 2724 = 0.00）。
- 样本外指标（base 成本，**样本外回测，不代表未来收益**）：CAGR −2.39%、最大回撤 13.33%、Calmar −0.179、
  Sharpe −0.653、PF 0.073、胜率 18.18%、盈亏比 0.329、笔数 11、成本占毛利 16.15%、`exp_r` −1.004；
  入场跳空超 1R 2 笔、`entry_abandon` 0。
- 蒙特卡洛（`meta.monte_carlo`，seed 0）：独立重抽样 p95 = 20.54%、回撤 > 25% 概率 0.4%；平稳块自助 p95 = 19.97%、
  0.1%；取更差者 p95 = 20.54% ≤ 25%、0.4% ≤ 5% → 该项通过。
- 与 D-69 作废运行相比，除 S3 口径（DC-13）外**全部指标逐项相同**（同一提交的配置与数据、确定性重放）；
  D-69 作废运行仍保留在 ledger（`void = D-69`，计入试验）。

### Q4 漏斗排查（S8 = 0.00 < 0.6）

账户风控 2020-03-09 进入 CAUTION（回撤 8.76%）、2020-06-17 进入 HALT_NEW（回撤 13.33%），此后至样本外结束
1414 个交易日未恢复；期间全部 ENTRY 被 `guard_halt_new` 拒绝（7461 条，占全部拒绝的 88%），实际成交只发生在 2020 年（11 笔）。
设计 §4.7 的恢复条件是「冷却 ≥ 5 交易日 且 影子账本期间累计 > 0R」；影子账本持续交易（S4 PASS），但累计 R 未转正，
属策略无正期望时的保护性停开仓，不是恢复路径缺失（`tests/test_guard.py::test_halt_recovery_requires_positive_shadow_r`）。
S1、S6 PASS 排除数据缺口；S2、S3 PASS 排除冷启动与边界缺陷。结论：S8 WARN 有明确解释，未发现数据、引擎或状态机缺陷。

## 12. 2026-12-09 判定

结论：failed

- 判定对象：`runs/R-A/auto-wf-20261208-190439`（唯一未作废运行；`runs/R-A/auto-wf-20261207-200839` 已按 D-69 作废）。
- 诊断来源：`progress/probe/R-A_diag_20261209.json`（`scripts/diag_summary.py` 汇总 11 个 `selected-diagnostic-*`
  运行：压力/极端成本、固定全池对照、`N`/`k_atr`/`delta_atr`/`m_vol` 各 ±20%）、
  TqBacktest 交叉验证（`progress/probe/verify_tq_R-A_20261209.json`，见 §12.1；因本会话先进入 K12 运维窗口、
  随后 R-B 正式 wf 期间冻结提交，安排在 wf 结束后的非运维时段补跑并单独提交）。
  诊断只用于否决，未用于改选尺度（`selected_scale = normal`，`trials` 仍为 3）。

| 门槛 | 实测 | 结论 |
| --- | --- | --- |
| 样本外 PF（压力成本） ≥ 1.3 | 0.029（9 笔，`selected-diagnostic-20261208-231622`） | 不通过 |
| 盈亏比 ≥ 2.0 | 0.329（基准成本 0.3289） | 不通过 |
| 胜率 ≥ 33% | 18.18% | 不通过 |
| 交易笔数（全池全样本外） ≥ 100 | 11 | 不通过 |
| §7.4 第 4 条 参数平原 ≤ 30% | 最大下降 4.90%（`k_atr=+0.2`；`N` 2.12%/2.22%、`k_atr=-0.2` 0.39%、`delta_atr` 2.12%/0.00%、`m_vol` 0.00%/0.00%）；基准 Calmar 为负，下降比例按绝对值计 | 通过 |
| §7.4 第 5 条 跨品种一致 ≥ 60% | 0/8（无品种达到 5 笔；最多为 c 4 笔、PF 0.293；FG/RM/fu/m/pp/rb 各 1 笔 PF 0、v 1 笔 PF 空） | 不通过 |
| §7.4 第 6 条 跨环境 ≤ 25% | 趋势年（2016/17/18/20/23/25）拼接最大回撤 13.02%，震荡年（2019/21/22/24/26）0.00% | 通过 |
| §7.4 第 7 条 蒙特卡洛 ≤ 25%、超 25% 概率 ≤ 5% | 独立重抽样 p95 20.54%（0.4%）、平稳块 p95 19.97%（0.1%），取 20.54% / 0.4% | 通过 |
| 判定前 `sanity.json` 不为 FAIL | WARN（S5 `guard_halt_new` 88%、S8 11/2724）；S3 按 DC-13 为 PASS | 通过（非 FAIL） |
| 极端成本 PF ≥ 1.0（观察项） | 0.0217（8 笔，`selected-diagnostic-20261208-233110`） | 不通过 |
| 固定全池对照（`--no-universe`，诊断项） | PF 0.6039、27 笔、最大回撤 12.29%（`selected-diagnostic-20261208-234535`）；该运行 sanity S1 FAIL（WH 等 23 个交易日指标无效）是禁用入池筛选后数据稀疏的副作用，只作记录、不用于判定 | 记录 |

- 基准成本主指标（**样本外回测，不代表未来收益**）：CAGR −2.39%、最大回撤 13.33%（1416 个交易日）、
  Calmar −0.179、Sharpe −0.653、PF 0.0731、胜率 18.18%、盈亏比 0.329、笔数 11、`exp_r` −1.004、
  成本占毛利 16.15%、入场跳空超 1R 2 笔、`entry_abandon` 0。
- `scale_usage`：A = conservative 9 折 / normal 2 折（逐折：折0 aggressive、折1/2 conservative、折3 aggressive、
  折4~7 conservative、折8~10 aggressive、折11 normal）；保守尺度时间占比 1414 个交易日 / normal 41 个交易日。
- 失败原因：压力 PF（0.029）、盈亏比（0.329）、胜率（18.18%）、笔数（11）四项硬门槛全部远低于设计 §7.5 趋势类要求；
  11 笔全部发生在 2020 年（折 0、aggressive 尺度），此后账户进入 HALT_NEW 并因影子账本累计 R 未转正而持续停开仓，
  后续年份没有样本可评估。参数平原、跨环境与蒙特卡洛通过，但不能抵消上述硬门槛。
- 变体轮次：失败原因不属于「风险标尺（`risk_period` 1h ↔ h4）」可解释的情形（PF、胜率、盈亏比与笔数同时不达标），
  按第四节第 5 步不设 R-A-V1。
- ledger 更新：`rounds[0].status = failed`、`runs[1].pass = false`、`trials = 3`、`trials_used = 33`（含已作废的重跑），
  `selected_scale = normal`。

## 13. 2026-12-10 判定作废（D-72）与重跑要求

- 来源：处理 R-B 正式 wf（`runs/R-B/auto-wf-20261209-192656`）的 Q4 漏斗诊断时发现 **D-72**：影子账本只按
  初始止损平仓，有利方向到 1.5R/2.5ATR 以上亦不上移止损，导致影子累计 R 结构性≈-1R/笔，
  `HALT_NEW` 的「影子累计 > 0R」与策略暂停的「≥ +2R」恢复条件实际不可达（规则页 Q5、设计 §7.10 P2/P4）。
  设计变更 **DC-14**：影子仓位的止损按 §4.6 与真实持仓同一状态机管理。
- 影响：R-A 的 `HALT_NEW`（2020-06-17 起 1414 个交易日未恢复）与本缺陷同源，§12 的判定依据
  （11 笔、PF 0.073、盈亏比 0.329、胜率 18.18%）在修复后可能改变，因此 §12 判定**作废**，
  `rounds[0].status` 改回 `pending`；`runs/R-A/auto-wf-20261208-190439` 保留并标 `void = "D-72"`
  （仍计 3 次试验，`trials_used` 不变）。
- 重跑条件：D-72/DC-14 的修复触及决策范围（`cta/stops.py`、`backtest/shadow.py`、`backtest/engine.py`），
  研究闸门要求重新发 `00-排查-独立安全审查.txt` 取得 PASS 后，按第四节第 3 步重跑 R-A（trials += 3）。

## 14. 2026-12-11 重跑接收与作废（D-75）

- 审查：`00` 已 PASS（`audit.head = 54acfa7`，`progress/audits/AUDIT_20261210.md`）；决策范围自该提交起为空。
- 运行：`runs/R-A/auto-wf-20261211-010046`（`--scale auto --mode wf --cost base`；后台作业 `r_a_wf_1211`，
  2026-12-11 01:00:45 启动、04:56 status=done、exit 0）；`trials += 3`（`trials_used` 36 → 39）。
  逐折尺度：折0/1/3/8/9/10 aggressive、折2/4/5/6/7 conservative、折11 normal；`selected_scale = normal`。
- `sanity.json`：`verdict = WARN`。S1 PASS、S2 PASS、S3 PASS（样本外首信号 +1 日）、S4 PASS、
  S5 PASS（最大拒绝原因 `guard_flatten` 56%）、S6 PASS、S7 PASS；S8 WARN（66 / 2724 = 0.02）。
- 样本外指标（base 成本，**样本外回测，不代表未来收益**）：CAGR −3.38%、最大回撤 18.28%、Calmar −0.185、
  Sharpe −0.581、PF 0.586、胜率 40.9%、盈亏比 0.847、笔数 66、成本占毛利 4.30%、`exp_r` −0.237；
  蒙特卡洛（seed 0）取更差者 p95 = 35.37%、超 25% 概率 36.6% → 不通过。
- Q4 漏斗排查（S8 = 0.02 < 0.6）：2020-03-09 回撤 8.76% → CAUTION；2020-06-17 回撤 13.33% → HALT_NEW，
  2020-06-24 影子 R > 0 恢复 CAUTION；2023-09-13 回撤 18.28% → FLATTEN，此后 557 个交易日无成交。
  TRIGGERED 合计 12,705（2018–2025 每年 46–3181），实际 66 笔的差距来自账户风控状态，不是数据或信号缺失。
- 排查中发现 **D-75**：`BacktestEngine._mark` 从未调用 `guard.on_flat_done()`，FLATTEN 永不进入 LOCKED，
  `on_new_day()` 的 `bt_lock_days` 模拟复位因此不可达（违反设计 §4.7、规则页 Q5）。复现测试
  `tests/test_engine.py::test_flatten_reaches_locked_and_sim_reset_allows_new_entries`（修复前 `flatten_events == []`）。
  修复提交 `9e3e1b6`：FLATTEN 且无持仓、无挂单时调用 `on_flat_done()`，由既有 `on_new_day()` 在 20 个交易日后
  模拟复位。修复后全量 pytest 653 passed、check_rules 0/0/0、verify_progress FAILURES 0。
- 处理：本运行受 D-75 影响，标 `void = "D-75"`（仍计 3 次试验），**不作判定**；轮次状态改回 `pending`
  （`trials = 9`，`trials_used = 39`）。修复触及决策范围，研究闸门要求重新发 `00` 取得 PASS 后，
  按第四节第 3 步重跑本轮的正式 wf（trials += 3）。
- 本会话启动的 R-A 诊断批处理（基于该作废运行）已按 K14 按 PID 停止，输出目录未入账。




