# R-B 预登记：策略 B 多周期趋势共振与均线回调

- 轮次：R-B（策略 B，batch 1）
- 预登记时间：2026-12-02（结果文件必须晚于本文件的提交）
- 数据末端：研究期 `research_end = 2026-05-29`；留出集本阶段不读取。

## 假设

以窄止损在趋势回调处入场，获得高 R 倍数盈利：日线 `Regime(θ)` 给出方向后，1H 均线多头（空头）排列且
价格回踩 `EMA20`（或 BOLL 中轨）企稳，趋势延续的概率高于随机，盈亏比 ≥ 2（设计 §5.4 目标）。

## 适配品种

设计 §5.9 默认品种：c、m、rb。

## 三档参数（逐字取自 `config/strategies.toml`）

| 参数 | conservative | normal | aggressive |
| --- | --- | --- | --- |
| theta | 0.6 | 0.4 | 0.25 |
| p_atr | 0.3 | 0.5 | 0.8 |
| ref | ema20 | ema20_or_boll | ema20_or_boll |
| W | 3 | 4 | 6 |
| break_prev_high | true | true | false |
| max_entries | 1 | 2 | 3 |
| T | 18 | 24 | 36 |

模块级口径：`ema_fast = 20`、`ema_slow = 60`、`boll_len = 20`、`boll_k = 2.0`、
`pullback_upper_atr = 0.3`、`invalid_pullback_atr = 2.0`、`swing_lookback = 20`、`stop_buffer_atr = 0.25`。

## Walk-Forward 设置

`--scale auto`：每折样本内 24 个月、样本外 6 个月、步长 6 个月，逐折按目标函数选尺度，拼接样本外评估。
命令：`python -m backtest.run --round R-B --strategies B --scale auto --mode wf --cost base`；计划试验数 3。

## 成本情景

主评估 `--cost base`（费率为 `config/costs.toml` 现行值与 `quote_commission` 回退，DC-07）；
诊断 `--cost stress`（必须通过）、`--cost extreme`（观察，PF 不得 < 1.0）。

## 判定门槛（照抄设计 §7.5 单策略趋势类与 §7.4 第 4~7 条）

- 样本外 PF（压力成本）≥ 1.3；盈亏比 ≥ 2.0；胜率 ≥ 33%；交易笔数 ≥ 100
- 参数平原（θ、p_atr、W 各 ±20%）Calmar 下降 ≤ 30%
- 跨品种一致：≥ 60% 品种样本外 PF > 1.0
- 跨环境一致：趋势年与震荡年拼接样本外最大回撤均 ≤ 25%
- 蒙特卡洛 95 分位回撤 ≤ 25%，超 25% 概率 ≤ 5%
- 全部满足 = passed；仅蒙特卡洛/分组回撤落在 20%–25% = conditional；其余 failed。

## 必须报告的诊断

压力与极端成本、蒙特卡洛、参数平原（θ / p_atr / W）、跨品种 PF、趋势/震荡年份分组、
固定全池对照（`--no-universe`）、TqBacktest 交叉验证（不可用则记 `not_executed`）。

## 预期笔数测算（只数信号，不看盈亏）

`scripts/signal_frequency.py --strategies B --scale normal --start 20220303 --end 20240229`
→ `progress/rounds/R-B_freq.json`：23.92 个月 43 个 ENTRY 信号（c 15、m 10、rb 18），月均 1.80。
样本外拼接约 27 个月 → 预期约 49 笔。

**测算值 49 < 100，按门槛大概率因笔数不足判 failed**（如实记录，不调参补救）。
