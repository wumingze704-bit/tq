# R-A 预登记：策略 A 波动率自适应通道突破

- 轮次：R-A（策略 A，batch 1）
- 预登记时间：2026-12-02（结果文件必须晚于本文件的提交）
- 数据末端：研究期 `research_end = 2026-05-29`，留出集（2026-06-01 ~ 2026-12-01）本阶段不读取。

## 假设

捕捉高弹性品种的大波段趋势：波动率已放大（ATR(20) ≥ k × SMA(ATR,100)）且日线方向不逆行时，
收盘突破前 N 根通道并按量能与持仓变化确认，趋势延续的收益足以覆盖成本（设计 §5.3 目标）。

## 适配品种

设计 §5.9 默认品种：FG、SA、MA（扩展品种只能经预登记变体加入）。

## 三档参数（逐字取自 `config/strategies.toml`）

| 参数 | conservative | normal | aggressive |
| --- | --- | --- | --- |
| period | h4 | 1h | 1h |
| N | 20 | 40 | 24 |
| k_atr | 1.2 | 1.1 | 1.0 |
| delta_atr | 0.3 | 0.2 | 0.1 |
| m_vol | 1.5 | 1.3 | 1.1 |
| oi_filter | true | true | false |
| oi_min | 0.5 | 0.0 | 0.0 |
| regime | same | not_against | off |
| theta | 0.6 | 0.4 | 0.25 |
| T | 18 | 24 | 36 |

模块级口径：`atr_sma_len = 100`、`oi_lookback = 3`、`oi_sma_len = 20`。

## Walk-Forward 设置（设计 §7.4 第 2 条）

- `--scale auto`：每折样本内 24 个月、样本外 6 个月、步长 6 个月；每折按目标函数在保守/正常/激进中选尺度，
  拼接全部样本外区间评估；`selected_scale` 取最后一折选中的尺度。
- 命令：`python -m backtest.run --round R-A --strategies A --scale auto --mode wf --cost base`
- 计划试验数：3（`--scale auto` 比较三档尺度）。

## 成本情景

- 主评估：`--cost base`（开平 1 跳、止损 2 跳、时段首根 +1 跳；费率为 `config/costs.toml` 现行值，
  当前为 2026-12-01 行情实测占位，见 DC-07，`fee_source = quote_commission`）。
- 诊断：`--cost stress`（必须通过）、`--cost extreme`（观察，PF 不得 < 1.0）。

## 判定门槛（照抄设计 §7.5 单策略趋势类与 §7.4 第 4~7 条）

- 样本外 PF（压力成本）≥ 1.3
- 盈亏比 ≥ 2.0
- 胜率 ≥ 33%
- 交易笔数（全池全样本外）≥ 100
- 参数平原：选中尺度 ±20% 扰动下拼接样本外 Calmar 下降 ≤ 30%
- 跨品种一致：适配品种中至少 60% 样本外 PF > 1.0
- 跨环境一致：趋势年与震荡年各自拼接样本外最大回撤均 ≤ 25%
- 蒙特卡洛：95 分位最大回撤 ≤ 25%，且回撤超过 25% 的概率 ≤ 5%（取有放回与平稳块自助中更差者）
- 全部满足为 passed；仅蒙特卡洛回撤 95 分位或分组最大回撤落在 20%–25% 为 conditional；其余为 failed。

## 必须报告的诊断（设计 §7.4 第 3、6、7、9 条）

1. 压力与极端成本（沿用同一组逐折尺度，不重新选择）。
2. 蒙特卡洛（1,000 次有放回 + 1,000 次平稳块自助，块长 10 笔，种子写入 `meta.json`）。
3. 参数平原：N、k_atr、delta_atr、m_vol 各 ±20%。
4. 跨品种一致性：各适配品种样本外 PF。
5. 趋势年份与震荡年份分组（`trend_share` 中位数划分）。
6. 固定全池对照（`--no-universe`）。
7. TqBacktest 交叉验证（凭据与权限可用时；否则记 `not_executed`）。

## 预期笔数测算（只数信号，不看盈亏）

`scripts/signal_frequency.py --strategies A --scale normal --start 20220303 --end 20240229`
输出 `progress/rounds/R-A_freq.json`：23.92 个月共 59 个 ENTRY 信号（FG 16、MA 15、SA 28），
月均 2.47 个。样本外拼接约 27 个月 → 预期约 67 笔。

**测算值 67 < 100，按门槛大概率因笔数不足判 failed**（届时如实记录，不通过调参补救）。
