# R-B 预登记：策略 B 多周期趋势共振与均线回调

- 轮次：R-B（strategy = B，研究批次 1，队列第 2 位）
- 预登记日期：2026-12-06
- 依据：设计 `03-strategy.md` §5.4（逻辑与三档参数表）、§5.12（趋势回调、优先级 1、槽位上限 2）、`05-backtest-rollout.md` §7.4、§7.5（趋势类）、§7.10
- 研究期：`20180116`–`20260529`；留出集 `20260601`–`20261201` 本次不读取

## 1. 假设

在日线趋势（Regime = `UP` / `DOWN`）明确时，1H 级回调到趋势均线附近并企稳（收盘重回 `EMA20_1h` 之上且收阳、必要时突破前一根高点）往往延续原趋势；
以回调段低点（减 0.25 ATR）作原始止损可得到很高的盈亏比，从而在胜率约三成时仍有正期望。窄止损是 B 的核心风险特征，风险标尺取 1H。

## 2. 适用品种

全部当日 `ACTIVE` 且 `ctx.warmed()` 为真的品种（动态交易池，无品种白名单；`C3a`），全池共用一组参数。

研究期内每日 ACTIVE 品种数分布（只数品种、不看盈亏；来源：诊断运行 `runs/diag/normal-diagnostic-20261205-230441-Bcopy`，
`scripts/round_freq.py` 统计，落档 `progress/probe/round_freq_B_20261205.json`）：

| 统计项 | 值 |
| --- | --- |
| 研究期交易日数 | 2027 |
| 最小 / p25 / 中位数 / p75 / 最大 | 0 / 3 / 6 / 22 / 43 |
| 均值 | 12.07 |
| ACTIVE 为 0 的交易日 | 196 |
| ACTIVE ≥ 15 的交易日占比 | 36.8% |

## 3. 三档参数表（逐字复制 `config/strategies.toml [B]`）

公共段：

```toml
[B]
enabled = true
scale = "normal"
max_scale = "aggressive"
risk_period = "1h"
max_slots = 2
priority = 1
allow_open = true
term_filter = "off"
tunable = ["theta", "p_atr", "W"]
ema_fast = 20
ema_slow = 60
boll_len = 20
boll_k = 2.0
pullback_upper_atr = 0.3
invalid_pullback_atr = 2.0
swing_lookback = 20
stop_buffer_atr = 0.25
```

| 参数 | 保守 | 正常 | 激进 |
| --- | --- | --- | --- |
| `theta` 日线斜率阈值 | 0.6 | 0.4 | 0.25 |
| `p_atr` 回踩下沿（ATR） | 0.3 | 0.5 | 0.8 |
| `ref` 回踩参照 | `ema20` | `ema20_or_boll` | `ema20_or_boll` |
| `W` 确认窗口 | 3 | 4 | 6 |
| `break_prev_high` 突破前高确认 | true | true | false |
| `max_entries` 单段趋势入场次数 | 1 | 2 | 3 |
| `T` 时间止损（1H 根数） | 18 | 24 | 36 |

- 风险标尺：`risk_period = "1h"`（`ATR_r = ATR(1h, 20)`，设计 §4.6）。
- 可调参数（§7.4 第 3 条扰动对象）：`theta`、`p_atr`、`W`。
- 期限结构过滤 F：本轮 `term_filter = "off"`。

## 4. Walk-Forward 设置（设计 §7.4 第 2 条）

- 命令：`.venv/Scripts/python.exe -m backtest.run --round R-B --strategies B --scale auto --mode wf --cost base`
- 样本内 24 个月、样本外 6 个月、步长 6 个月；样本内按 `objective = Calmar_IS − penalty_trades`（`Calmar_IS ≤ 0` 时取 `Calmar_IS`；
  单策略全池样本内笔数 < 100 时 `penalty_trades = 0.5`）在三档中选一档；
- 样本外整段连续运行一次（`trade_start` = 第一折样本外起点，`data_end = 20260529`），折边界只切换尺度、不重置状态（§5.14、§7.1）。
- 折数 12，样本外区间（与 R-A 相同）：20200102–20200630、20200701–20201231、20210104–20210630、20210701–20211231、
  20220104–20220630、20220701–20221230、20230103–20230630、20230703–20231229、20240102–20240628、20240701–20241231、
  20250102–20250630、20250701–20251231。

## 5. 成本情景

- 主评估 `--cost base`：滑点 开/平 1 跳、止损 2 跳、时段首根额外 1 跳；手续费按 `costs.toml [broker]`
  （成交额 0.01%、不低于交易所标准、平今 3 倍）；保证金 = 交易所标准 + 1%（设计 §7.2）。
- 压力成本用于 §7.5 的"样本外 PF（压力成本）"门槛；极端成本只观察（PF ≥ 1.0）。`[broker]` 本轮不修改。

## 6. 计划试验数

`--scale auto` 的 wf → **trials += 3**。开始前 `trials_used` + 3 ≤ `trial_budget` − 7 才可运行（指令第三节第 4 条）。
（R-B 实际开始时间在 R-A 判定之后，届时按 ledger 的 `trials_used` 重新核对预算。）

## 7. 判定门槛（照抄设计 §7.5 与 §7.4 第 4~7 条）

单策略（趋势类，B）：

| 指标 | 门槛 |
| --- | --- |
| 样本外 PF（压力成本） | ≥ 1.3 |
| 盈亏比 | ≥ 2.0 |
| 胜率 | ≥ 33% |
| 交易笔数（全池全样本外） | ≥ 100 |

§7.4 第 4~7 条（必要条件）：参数平原 Calmar 下降 ≤ 30%；样本外笔数 ≥ 5 的品种中 ≥ 60% 的 PF > 1.0；
趋势年与震荡年各自拼接样本外最大回撤 ≤ 25%；蒙特卡洛（独立 + 平稳块各 1,000 次，取更差）回撤 95 分位 ≤ 25% 且超 25% 概率 ≤ 5%。

判定前 `sanity.json` 不得为 FAIL；`S8` < 0.6 或结果反常时先做漏斗诊断（§7.4 第 11 条、规则页 Q4）再判定。
`conditional` 仅限：其他全部满足、仅蒙特卡洛回撤 95 分位或分组最大回撤落在 20%–25%。其余判 `failed`，禁止调参补救。

## 8. 必须报告的诊断清单（第 3 步第 2) 项）

压力与极端成本、蒙特卡洛、参数平原（`theta`、`p_atr`、`W` 各 ±20%）、跨品种一致性（笔数 ≥ 5 的品种样本外 PF）、
趋势年/震荡年分组、固定全池对照（`--no-universe`）、`scale_usage`、TqBacktest 交叉验证（不可用时记 `not_executed`）。

## 9. 预期笔数

预期笔数：2436

- 计算方式：样本外月数（12 折 × 6 = 72）× 研究期前 24 个月（`201801`–`201912`）月均 TRIGGERED（33.8333，合计 812，无零信号月）。
- 信号计数来源：诊断运行 → `runs/diag/normal-diagnostic-20261205-230441-Bcopy`（kind = diagnostic，trials = 0，不属于本轮 runs），
  统计落档 `progress/probe/round_freq_B_20261205.json`。
- 72 × 33.8333 = 2436（取整）。该测算值 ≥ 100。

## 10. 2026-12-10 正式 wf（运行作废：D-72）

- 运行：`runs/R-B/auto-wf-20261209-192656`（`--scale auto --mode wf --cost base`；后台作业 `r_b_wf_1209`，
  2026-12-09 19:26 启动，status=done、exit 0）；`trials += 3`（`trials_used` 33 → 36）。
- 逐折尺度：折0 conservative、折1 conservative、折2 aggressive、折3 aggressive、折4 conservative、
  折5 aggressive、折6 aggressive、折7 conservative、折8 normal、折9 aggressive、折10 aggressive、折11 aggressive；
  `selected_scale = aggressive`（设计 §5.14：进入模拟/影子/实盘时激进一律降为正常）。
- `sanity.json`：`verdict = WARN`。S1 PASS、S2 PASS、S3 PASS（样本外首信号 +1 日）、S4 PASS（最长非 NORMAL 1311 个交易日）、
  S5 WARN（`IGNORE_OTHER_OWNER` 占 98%，5647 条）、S6 PASS、S7 PASS、S8 WARN（12 / 2436 = 0.00）。
- 样本外指标（base 成本，**样本外回测，不代表未来收益**）：CAGR 0.21%、最大回撤 7.09%、Calmar 0.030、Sharpe 0.099、
  PF 1.088、胜率 41.67%、盈亏比 1.523、笔数 12、`exp_r` 0.223、成本占毛利 4.22%。
  12 笔全部发生在 2020 年（折 0 8 笔、折 1 4 笔），2020-08-07 之后无成交。
- Q4 漏斗诊断（S8 < 0.6）：
  - 2020-08-07 权益 38226（回撤 7.09%）进入 `CAUTION`，同日策略 B 因**连续 6 笔亏损**被暂停；此后至 2025-12-31
    共 1311 个交易日 `guard_state = CAUTION`、`paused = ["B"]`，再无成交。恢复条件是「影子累计 ≥ +2R」。
  - 影子账本 940 笔：`SHADOW_STOP` 867、`SHADOW_END` 61、`SHADOW_EXIT` 12；仅 16 笔为正，均值 **-1.009R**；
    暂停后 848 笔累计 R 从未 > 0（最大 0.0，最小 -957.37）。
  - 结论：影子仓位只按**初始止损**平仓，有利方向到 1.5R/2.5ATR 以上也不上移止损，任何使用保本/吊灯/阶梯止损的
    策略在影子账本中都会以 -1R 收场——恢复条件结构性不可达（规则页 Q5、设计 §7.10 P2/P4）。同一运行 12 笔真实成交中
    5 笔 `mfe_r ≥ 1.5`，按初始止损口径这 5 笔都会变成 -1R（真实 +2.68R → 初始止损口径 -11.7R）。
  - 记 **D-72**（OPEN → 设计变更 **DC-14**：影子仓位止损按 §4.6 与真实持仓同一状态机管理）。
- 处理：本运行按 D-72 **作废**（`void = "D-72"`，仍计 3 次试验），**不作判定**；修复触及决策范围，
  研究闸门要求重新发 `00-排查-独立安全审查.txt` 取得 PASS 后重跑本轮正式 wf（trials += 3）。

