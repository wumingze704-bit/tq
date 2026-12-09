# 商品期货 CTA 系统 · 交易池与风控

> 前置阅读：`00-overview.md`（全局约束、架构、核心数据结构）。

## 4. 动态交易池过滤与资金风控引擎

### 4.1 候选品种（全市场，规则生成）

交易池不设固定品种名单。候选品种 = `universe.toml [pool].permitted_exchanges`（SHFE、DCE、CZCE、GFEX）上市的全部商品期货品种，排除 `[pool].excluded_products`，由 `scripts/discover_products.py` 生成（`01-data.md` §3.10）。全部策略作用于当日 `ACTIVE` 品种，不设策略品种白名单。

- INE（原油、低硫燃料油、20 号胶、国际铜、集运指数等"特定品种"）不在允许范围内：个人客户参与特定品种需单独满足资金与知识测试要求，3 万元账户不具备。CFFEX 金融期货单手保证金远超安全线，不在允许范围内。
- 合约乘数、最小变动价位、交易时段运行时一律以 `quote.volume_multiple`、`quote.price_tick`、`quote.trading_time` 为准，回测取 `data/contracts.json`。
- 调度层按 `quote.trading_time` 通用处理至 02:30 收盘的品种。

板块与初始相关性簇（`discover_products.py` 据此写入 `[products.*]`；表中没有的新品种按"产业链归属"归入最接近的板块，`cluster` 取品种代码自身；之后由 §4.3 的月度相关性复核补充限制）：

| 板块       | 相关性簇：品种                                                                                                                       |
| ---------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| 黑色建材   | 成材：rb、hc、wr；铁矿：i；煤焦：j、jm；铁合金：SF、SM；玻璃纯碱：FG、SA；不锈钢镍：ss、ni                                           |
| 有色金属   | 铜：cu；铝：al、ao；锌铅：zn、pb；锡：sn                                                                                             |
| 新能源材料 | 新能源：si、lc、ps                                                                                                                   |
| 贵金属     | 贵金属：au、ag                                                                                                                       |
| 能源化工   | 油品：bu、fu、pg；聚酯：TA、PX、eg、PF；烯烃：pp、l；煤化工：MA、UR；氯碱：v、SH；苯乙烯：eb；橡胶：ru、br                           |
| 农产品     | 蛋白粕：m、RM；大豆：a、b；油脂：y、p、OI；玉米：c、cs；养殖：lh、jd；果品：AP、CJ；花生：PK；稻麦：rr、WH、PM、RI、LR、JR；菜籽：RS |
| 软商品     | 棉花：CF、CY；白糖：SR；纸浆：sp                                                                                                     |

### 4.2 每日入池筛选

每个交易日 15:15（回测：交易日最后一根 1H 结算后）执行，结果写入 `state.json`，作用于下一交易日（含其夜盘）。`L`、`R_max` 按 §4.4 用当日的 `E_ref` 计算。

| 序号 | 条件             | 阈值                                                                                                                                  | 不满足时                      |
| ---- | ---------------- | ------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------- |
| 1    | 主力合约可交易   | 非交割月前一个月，距最后交易日 > 30 个自然日                                                                                          | 剔除                          |
| 2    | 单手保证金安全线 | 不在池：`margin_est ≤ L`；已在池（前一日 ACTIVE 或 WATCH）：`margin_est > pool_margin_exit_mult × L` 连续 `pool_exit_days` 日才不满足 | 剔除                          |
| 3    | 流动性           | 主力 20 日均成交量 ≥ 10 万手 且 持仓量 ≥ 10 万手                                                                                      | 5–10 万手为观察，< 5 万手剔除 |
| 4    | 风险可行性       | `(2 × ATR(1H,20) + 2 × price_tick) × 乘数 + roundtrip_fee ≤ pool_feasible_ratio × R_max`                                              | 观察（仅出信号不开仓）        |
| 5    | 价格颗粒度       | ATR(1H,20) / price_tick ≥ 6                                                                                                           | 观察                          |
| 6    | 极端行情         | 近 3 个交易日无封板（定义见下）                                                                                                       | 剔除 5 个交易日               |
| 7    | 数据完整         | 近 20 交易日无缺口、无可疑跳变                                                                                                        | 观察                          |
| 8    | 最小开仓手数     | `quote.open_min_limit_order_volume ≤ 1` 且 `quote.open_min_market_order_volume ≤ 1`                                                   | 剔除                          |
| 9    | 账户权限         | 交易所 ∈ `permitted_exchanges` 且品种 ∉ `excluded_products`、∉ `disable_products`                                                     | 剔除                          |
| 10   | 预热完成         | 该品种全部启用策略所需指标均已有效（`05-backtest-rollout.md` §7.1"预热与样本边界"）                                                   | 剔除（原因 `WARMUP`）         |

输出三类状态：`ACTIVE`（可开仓）、`WATCH`（计算信号写入影子账本，不下单）、`EXCLUDED`。品种由 `ACTIVE` 降级时，已有持仓按原止损规则继续管理直至退出。处于规则 2 滞回区（L < margin_est ≤ 1.15 × L）的品种保持 `ACTIVE`（交易池与 E 的排名样本保持连续），但开仓仍被 §4.5 第 7 条拒绝，这是有意设计。规则 10 只由数据与 `warmup_bars` 决定，与回测的 `trade_start` 无关（`05-backtest-rollout.md` §7.1）。

口径：

- 流动性取主连前 `liq_window_days` 个交易日日线的 `volume` 均值与最后一日 `close_oi`；ATR 取复权 1H；保证金与 `roundtrip_fee` 取真实价格（`01-data.md` §3.5 第 7 条）。规则 4 是池级粗筛，统一用 ATR(1H)；`risk_period = h4` 的策略由 §4.5 第 9 条逐笔把关。
- 封板：一根 1H 的 `high == low`，且该价与涨跌停价相差 ≤ `limit_lock_tol_ticks`（2）跳。实盘涨跌停价取 `quote.upper_limit/lower_limit`；回测取 `该合约前一交易日真实收盘价 × (1 ± limit_pct)`（结算价不可得，容差放宽到 2 跳以吸收收盘价与结算价之差）。
- 回测逐日按本节规则用当时可得的数据与当时的 `E_ref` 重算交易池（与实盘同一时点：交易日 d 日终计算），结果作用于下一交易日；规则 1 的最后交易日取 `data/contracts.json` 的 `expire_datetime`；规则 8 在回测中视为通过。

单手保证金预估 `margin_est`（按运行模式取值）：

| 模式              | 来源                                                                                                                                                                                                       | 说明                                                                                                                                                                      |
| ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `live`            | `TqScenario(api, account=当前账户, positions=api.get_position(), init_balance=account.balance)` 中 `scenario_insert_order(symbol, "BUY", "OPEN", 1, last_price)` 前后 `scenario_get_account().margin` 之差 | 账户专属保证金率（徽商为交易所标准 + 1%）；首次查询同步阻塞，CTP 约每秒 1 个新合约，只在 15:15 日终任务中执行，不进入主循环                                               |
| 其他              | `underlying_symbol` 具体合约的 `quote.margin` × (1 + `margin_add` / 交易所保证金率)                                                                                                                        | `quote.margin` 是交易所口径的每手保证金金额，不是比率（主连 `KQ.m@` 的 `margin` 为空，不能用）；`shadow`（TqKq）与 `paper`（TqSim）的账户保证金率不是徽商费率，一律用本口径；`live` 中 `TqScenario` 查询失败时也用本口径并告警 WARN |
| `backtest`        | 前一交易日真实收盘价 × 乘数 × `broker_margin_rate(product)`                                                                                                                                                | `broker_margin_rate` 按 `05-backtest-rollout.md` §7.2 计算（交易所保证金率 + `margin_add`）；历史上交易所临时调整不可得，压力情景另加 `margin_add_stress`；禁止使用复权价 |

- 实盘每次成交后读取 `position.margin` 反推实际保证金率，写入 `state/costs_actual.toml` 并告警 INFO；冻结的 `costs.toml` 不修改（`00-overview.md` §1.6）。
- 交易所临时上调保证金（节假日、极端行情）后，次日入池筛选自动生效。

### 4.3 板块与相关性限额

| 规则           | 限额                                                                                              |
| -------------- | ------------------------------------------------------------------------------------------------- |
| 同一相关性簇   | 最多 `max_per_cluster`（1）个持仓                                                                                     |
| 同一板块       | 最多 `max_per_sector`（2）个持仓                                                                                     |
| 同一板块同方向 | 最多 `max_per_sector_direction`（2）个持仓，且两者不得同属一簇                                                                 |
| 相关对         | 每月按时点计算 `window_days`（60）日日收益相关系数，> `pair_threshold`（0.7）的品种对记为"相关对"；同一相关对的两个品种最多 1 个持仓 |

相关对只做两两限制，不做传递合并（A 与 B、B 与 C 相关不推出 A 与 C 相关），避免全市场时把整个板块链成一簇。相关对在月度复核日更新，作用于之后的交易日。

### 4.4 参考权益、资金档位与净值单位

定投资金以净值单位记账，回撤与收益统计不受出入金干扰。

```text
初始：units = 30000，nav = 1.0
每日：nav = equity / units
入金 D（检测 account.deposit 增量）：units += D / nav_before_deposit
出金 W：units -= W / nav_before_withdraw
回撤：dd = 1 − nav / peak_nav
```

参考权益与比例限额（全部资金比例类限额统一用 `E_ref`；Heat、总保证金、资金余量、单日亏损用动态权益 `E`）：

```text
E_ref(d) = min(equity_eod(d), 近 equity_ref_days 个交易日 equity_eod 的均值)   # 涨时滞后、跌时立即收紧
# equity_eod(d)：交易日 d 日终时点的权益（实盘为 15:15 日终任务读取的 account.balance；回测为 d 最后一根 1H 结算后的盯市权益）。
# E_ref(d) 在 d 日终计算，作用于 d 之后第一个交易日（含夜盘）的交易池与开仓校验，回测与实盘同一时点。
L(d)     = per_lot_margin_pct × E_ref(d)          # 单手保证金安全线，3 万 → 5,000，6 万 → 10,000
R_max(d) = per_trade_pct × E_ref(d)                # NORMAL；3 万 → 600
R_max(d) = caution_r_pct × E_ref(d)                # CAUTION；3 万 → 400
```

入金当日 `E_ref` 不会跳升（均值滞后），定投不会让交易池与风险上限突变；回撤时 `E_ref` 立即下降，交易池与风险上限同步收紧。

| E_ref          | 最大持仓品种 | 单笔风险上限 R_max | 单手保证金安全线 L | 总保证金上限    |
| -------------- | ------------ | ------------------ | ------------------ | --------------- |
| E_ref < 36,000 | 3            | 2% × E_ref         | E_ref / 6          | 45%E（硬 50%E） |
| E_ref ≥ 36,000 | 4            | 2% × E_ref         | E_ref / 6          | 45%E（硬 50%E） |

档位由 `[position].max_products_tiers` 给出；实际上限 = min(档位上限, `CAUTION` 时 `caution_max_products`, `candidate.conditional` 时 `conditional_max_products`, overlay 的 `max_products_cap`)。

单品种 2 手等扩容方案默认关闭，开启前必须独立完成 `05-backtest-rollout.md` 的全部验证。

### 4.5 开仓前校验管线（RiskEngine）

校验按顺序执行，任一失败立即拒绝并记录 `reject_reason`。每通过一笔，组合的预计保证金与 Heat 立即更新，供同批次后续信号使用。

| 序号 | 校验                 | 规则                                                                                                                                                                                                                 |
| ---- | -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1    | 系统状态             | `CircuitBreaker` 无激活熔断，`AccountGuard` 为 `NORMAL` 或 `CAUTION`，控制命令非 `PAUSE`                                                                                                                             |
| 2    | 交易池               | 品种当日状态为 `ACTIVE`                                                                                                                                                                                              |
| 3    | 品种锁               | 该品种无持仓、无在途订单；本策略在该品种不在冷却期（§4.6）                                                                                                                                                                                 |
| 4    | 全局槽位             | 当前持仓数 < 实际上限（§4.4 末尾）                                                                                                                                                                                   |
| 5    | 策略槽位             | 该策略持仓数 < `max_slots`，且该策略 `allow_open = true`                                                                                                                                                             |
| 6    | 板块限额             | 满足 §4.3（含相关对）                                                                                                                                                                                                |
| 7    | **单手保证金安全线** | `margin_est ≤ L`                                                                                                                                                                                                     |
| 8    | 总保证金             | `(已占用 + 在途冻结 + margin_est) / E ≤ 45%`，任何情况下 ≤ 50%                                                                                                                                                       |
| 9    | 单笔风险             | `risk_money ≤ R_max`（`NORMAL` 为 `per_trade_pct × E_ref`，`CAUTION` 为 `caution_r_pct × E_ref`）                                                                                                                    |
| 10   | 组合 Heat            | 未保本持仓风险之和 + 本笔 ≤ 8%E（`CAUTION` 为 5%E）                                                                                                                                                                  |
| 11   | 止损距离下限         | `stop_dist` ≥ `min_stop_ticks`（5）跳（ATR 下限已由 §4.6 的 clip 保证）                                                                                                                                                         |
| 12   | 市场状态             | 处于 `quote.trading_time` 定义的交易时段且报价 10 秒内有更新；买一卖一价差 ≤ 2 跳；距涨跌停价 ≥ 2 × ATR(1H)；开盘 60 秒内不开仓。回测：前两项视为通过，涨跌停价按 §4.2 口径近似                                      |
| 13   | 换月窗口             | 次主力（到期晚于当前主力的合约中前一交易日 `close_oi` 最大者）前一交易日日线 `close_oi` ≥ `roll_block_oi_ratio`（0.8）× 当前主力前一交易日日线 `close_oi` 时，不在当前主力开仓（回测与实盘同一口径，不用实时持仓量） |
| 14   | 节假日               | 本交易日与下一交易日之间的自然日差 − 1 ≥ `holiday_min_closed_days`（3）时，本交易日不开新仓                                                                                                                          |
| 15   | 资金余量             | 开仓后 `account.available ≥ 50%E`（回测：E − 已占用保证金 − margin_est ≥ 50%E）                                                                                                                                      |

单笔风险金额：

```text
stop_distance = signal.stop_dist                            # §4.6 约束后的距离，点数
risk_money    = (stop_distance + slip_stop_ticks × price_tick) × multiplier + roundtrip_fee
roundtrip_fee = open_fee + max(close_fee, close_today_fee)  # 元/手，按真实价格计算（05-backtest-rollout.md §7.2）
```

单笔风险超限时直接放弃信号，不收窄止损去迁就预算。

成交后核对：开仓成交后的实际单手保证金（实盘 `position.margin`，回测按成交价重算）> L 时，发 WARN 并记录 `margin_over_cap`，不强制平仓；该品种次日按 §4.2 重新入池判定。

### 4.6 持仓止损状态机（StopManager）

每个策略在配置中指定风险标尺周期 `risk_period ∈ {1h, h4}`。止损距离、R、保本、吊灯统一使用该策略的风险标尺 `ATR_r = ATR(risk_period, 20)`（Wilder 平滑，复权 1H 或由其合成的 H4 序列），开仓时确定，持仓期间不变。全部价格（entry、stop、MFE/MAE、触发判断）均为持仓合约的真实价格；ATR 点数不受复权平移影响。

```mermaid
stateDiagram-v2
    [*] --> PENDING_ENTRY: 开仓意图通过校验
    PENDING_ENTRY --> INITIAL: 成交，写入初始止损
    PENDING_ENTRY --> [*]: 超时/偏离放弃
    INITIAL --> BREAKEVEN: MFE ≥ 1.5R（1H 结算判定）
    BREAKEVEN --> TRAILING: 吊灯线或阶梯止损 > 保本价
    INITIAL --> PENDING_EXIT: 触及止损 / 时间止损 / 策略退出 / 节前处理 / 风控强平
    BREAKEVEN --> PENDING_EXIT: 触及保本价 / 策略退出 / 风控强平
    TRAILING --> PENDING_EXIT: 触及吊灯线或阶梯止损 / 策略退出 / 风控强平
    INITIAL --> ROLLING: 换月计划执行（04-live-ops.md §6.2）
    BREAKEVEN --> ROLLING: 换月计划执行
    TRAILING --> ROLLING: 换月计划执行
    ROLLING --> PENDING_EXIT: 旧腿成交前触及止损（取消换月，改为止损平仓）
    ROLLING --> INITIAL: 新腿成交且 phase_before_roll = INITIAL
    ROLLING --> BREAKEVEN: 新腿成交且 phase_before_roll = BREAKEVEN
    ROLLING --> TRAILING: 新腿成交且 phase_before_roll = TRAILING
    ROLLING --> CLOSED: 新腿放弃（ROLL_ABORT）
    PENDING_EXIT --> CLOSED: 平仓成交
    CLOSED --> [*]: 写流水，进入冷却
```

| 规则       | 定义                                                                                                                                                                                                                                                                                                           |
| ---------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------- | ------------------------------------------------------------------------------------------------- |
| 止损距离   | 策略给出原始止损 `stop_raw`（未给出时 `stop_raw = ref_price ∓ initial_atr_mult × ATR_r`）；`stop_dist = clip(abs(ref_price − stop_raw), min_initial_atr_mult × ATR_r, initial_atr_mult × ATR_r)`，向上取整到跳，写入 `Signal.stop_dist` |
| 成交定止损 | 成交后 `initial_stop = fill_price − direction × stop_dist`；R = `stop_dist`。回测与实盘相同                                                                                                                                                                                                                    |
| 入场根     | 成交所在的 1H 即参与止损检查与 MFE/MAE 统计（回测成交在开盘价，整根区间均晚于成交）；实盘该根的 MFE/MAE 取成交后 quote 的极值                                                                                                                                                                                  |
| 1R 金额    | `r_money = (R + slip_stop_ticks × price_tick) × multiplier + roundtrip_fee`                                                                                                                                                                                                                                    |
| 保本触发   | 持仓以来最有利价格（MFE，按已结算 1H 的 high/low）≥ entry ± 1.5R                                                                                                                                                                                                                                               |
| 保本价     | 多头 `ceil_tick(entry + roundtrip_fee / multiplier + 1 × price_tick)`；空头 `floor_tick(entry − roundtrip_fee / multiplier − 1 × price_tick)`                                                                                                                                                                  |
| 吊灯止盈   | 多头 `chandelier = floor_tick(mfe_price − 2.5 × max(ATR_r_now, 0.8 × ATR_r_entry))`，`mfe_price` 即开仓以来已结算 1H 最高价；空头对称（`ceil_tick`，开仓以来最低价）。`ATR_r_now` 为最近一根已结算的 `risk_period` K 线上的值                                                                                  |
| 阶梯止损   | 仅 `PositionState.ladder_step` 非空的持仓（策略 G，`03-strategy.md` §5.8），由 StopManager 计算：进入 `BREAKEVEN` 后，`step_price = ladder_step`，`k = floor((mfe_price − entry) / step_price)`（空头对称），`k ≥ 2` 时 `ladder = floor_tick(entry + (k − 1) × step_price)`（空头 `ceil_tick(entry − (k − 1) × step_price)`），写入 `PositionState.ladder_stop` |
| 止损单调   | `stop = max(stop_prev, breakeven, chandelier, ladder)`（空头取 min；不适用的项不参与），任何情况下不回退                                                                                                                                                                                                       |
| 平今规避   | 止损类离场（STOP、BREAKEVEN、TRAIL、GUARD、HOLIDAY、ROLL_ABORT）不延后；其他离场（STRATEGY、TIME）若 `exit.trading_day == entry.trading_day`，延后至下一交易日首根 1H 结算执行，届时不再复核离场条件（`00-overview.md` §1.4 第 6 条） |
| 时间止损   | `bars_held ≥ T` 且 MFE < 0.5R 时在该根结算离场；T 单位恒为 1H 根数（`risk_period = h4` 的策略同样按 1H 根数计），由策略参数表定义（`03-strategy.md`）                                                                                                                                                          |
| bars_held  | 只对已结算且有成交的 1H 计数（无成交槽位不计），回测与实盘相同                                                                                                                                                                                                                                                 |
| 节前处理   | 本交易日与下一交易日之间的自然日差 − 1 ≥ `holiday_min_closed_days` 时，本交易日 `holiday_exit_time`（14:50）`INITIAL` 状态持仓离场，`BREAKEVEN`/`TRAILING` 保留。回测以该交易日最后一根 1H 的收盘价 ∓ `slip_exit_ticks` 成交                                                                                   |
| 冷却期     | 任何原因平仓后，同策略同品种 `cooldown_bars`（6）根 1H 内不再开仓，其他策略不受限；策略内部的额外冷却条件（如 A 的"先出现一根 close < upper"）另行叠加 |

止损线在 1H 结算时更新（`risk_period = h4` 的策略，吊灯中的 `ATR_r_now` 只在 H4 结算时更新，`mfe_price` 仍按每根 1H 更新），作用于下一根。

触发机制：

- 触发基于实时价格判断：
  - 多头：`last_price ≤ stop` 且（`bid_price1 ≤ stop` 或 `bid_price1` 无效：NaN、0 或 ≤ `lower_limit`）；空头：`last_price ≥ stop` 且（`ask_price1 ≥ stop` 或 `ask_price1` 无效：NaN、0 或 ≥ `upper_limit`）。
  - `last_price` 连续 `trigger_confirm_updates`（3）次更新均越过 stop 时直接触发，不再要求盘口确认。
- 国内交易所不提供原生止损单，止损由本地 `StopManager` 监控并通过 `Executor` 发出平仓限价单。进程不在线期间持仓无保护，由 `04-live-ops.md` §6.3 的自动恢复与 §6.6 的守护机制兜底。
- 集合竞价与休市期间的触发进入队列，连续竞价开始后立即执行；开盘价已越过止损价时按市场价离场，实际亏损可能超过 1R，计入跳空统计。
- 报单价被夹到涨跌停价时不撤单、不重报，保持排队；只有对手盘恢复（多头平仓：`bid_price1` 有效且 > `lower_limit`；空头对称）后才撤单，按对手价 + `stop_extra_ticks` 重报。封板期间 CRITICAL 告警按 10 分钟去重。

持仓数据结构 `PositionState` 定义于 `00-overview.md` §2.6。

### 4.7 账户风控状态机（AccountGuard）

```mermaid
stateDiagram-v2
    [*] --> NORMAL
    NORMAL --> CAUTION: 净值回撤 ≥ 7%
    CAUTION --> NORMAL: 回撤 < 4%
    CAUTION --> HALT_NEW: 回撤 ≥ halt_trigger
    NORMAL --> HALT_NEW: 回撤 ≥ halt_trigger
    HALT_NEW --> CAUTION: 冷却 ≥ 5 交易日 且 影子账本期间累计 > 0R，或人工恢复
    HALT_NEW --> FLATTEN: 回撤 ≥ 18%
    CAUTION --> FLATTEN: 回撤 ≥ 18%
    NORMAL --> FLATTEN: 回撤 ≥ 18% 或 人工清仓
    CAUTION --> FLATTEN: 人工清仓
    HALT_NEW --> FLATTEN: 人工清仓
    FLATTEN --> LOCKED: 全部平仓完成
    LOCKED --> CAUTION: 人工复位（仅 paper、shadow 与回测模拟）
```

`halt_trigger` 初始为 `halt_dd`（12%）。由 `HALT_NEW` 恢复到 `CAUTION` 时记录当时回撤 `dd_resume`，并置 `halt_trigger = max(halt_dd, dd_resume + halt_rearm_extra_dd)`；回撤 < `recover_dd` 回到 `NORMAL` 时 `halt_trigger` 复位为 `halt_dd`。AccountGuard 的回撤一律按风控峰值 `guard_peak_nav` 计算，`FLATTEN` 阈值 18% 也按它绝对计算，不受 `halt_trigger` 影响。`guard_peak_nav` 平时等于 `peak_nav`；人工复位（或回测模拟复位）时置为当时的 `nav`，否则复位后回撤仍 ≥ 18% 会立即再次强平。绩效统计的 `peak_nav` 与最大回撤不因复位而改变。`halt_trigger`、`dd_resume`、`guard_peak_nav` 写入 `state.json`。

| 状态       | 新开仓 | 持仓管理     | 参数                                                                  |
| ---------- | ------ | ------------ | --------------------------------------------------------------------- |
| `NORMAL`   | 允许   | 正常         | 档位上限、R_max、Heat 8%                                              |
| `CAUTION`  | 允许   | 正常         | 最多 2 个品种、`caution_r_pct × E_ref`、Heat 5%、所有策略强制保守尺度 |
| `HALT_NEW` | 禁止   | 正常止损止盈 | 策略继续运行，信号写入影子账本                                        |
| `FLATTEN`  | 禁止   | 全部平仓     | 平仓完成进入 `LOCKED`                                                 |
| `LOCKED`   | 禁止   | 无持仓       | `live` 模式不接受复位：停止执行器，以 `shadow` 模式重新启动并重新完成影子盘验收（`05-backtest-rollout.md` §7.6 回退规则）；`paper`/`shadow` 中由 `resume` 执行复位                                          |

附加规则：

| 规则         | 阈值                                                                                        | 动作                                                |
| ------------ | ------------------------------------------------------------------------------------------- | --------------------------------------------------- |
| 单日亏损     | 当日权益较 `pre_balance`（上一交易日结算权益，扣除当日出入金）下降 ≥ 3%；交易日从夜盘开始计 | 当日剩余时间禁止新开仓                              |
| 策略连亏     | 同一策略连续 4 笔亏损                                                                       | 该策略降为保守尺度                                  |
| 策略连亏     | 同一策略连续 6 笔亏损                                                                       | 该策略暂停实盘，仅写影子账本；影子累计 ≥ +2R 后恢复 |
| 保证金风险度 | `account.risk_ratio` ≥ 60%                                                                  | 禁止新开仓，CRITICAL 告警                           |
| 保证金风险度 | `account.risk_ratio` ≥ 80%                                                                  | 按浮亏从大到小逐个平仓直至 < 60%                    |

权益计算频率：实盘按 `account` 实时值；回测在每根 1H 结算时按各持仓合约该根收盘价盯市，回撤、状态迁移、单日亏损、风险度都在该时刻判定，`pre_balance` 取上一交易日最后一根 1H 结算后的权益，`risk_ratio = 已占用保证金 / 权益`。

回测中的恢复路径（与实盘同构，缺一不可，否则回测会在一次回撤后永久停止开仓）：

- **影子账本**：`HALT_NEW` 期间、策略暂停期间被拒的 `ENTRY` 信号，按与真实成交相同的撮合规则（§7.1）在影子账本中开平仓，按 R 计盈亏；影子仓位的止损与真实持仓同样按 §4.6 管理（初始止损、保本、吊灯、阶梯、时间止损、节前处理），策略 `EXIT` 与反向 `ENTRY` 同样作用于影子仓位；`HALT_NEW → CAUTION` 的"影子账本期间累计 > 0R"与策略恢复的"影子累计 ≥ +2R"都读取影子账本。
- **人工复位模拟**：`LOCKED` 持续 `bt_lock_days`（20）个交易日后，回测模拟一次人工复位：状态回到 `CAUTION`，`guard_peak_nav` 置为当时的 `nav`，`halt_trigger` 复位；该事件写入 `metrics.json` 的 `meta.flatten_events`，报告逐次列出。最大回撤等绩效指标仍按原始净值曲线计算，不因复位而重置。

### 4.8 异常熔断（CircuitBreaker）

| 熔断类型            | 触发条件                                                           | 动作                                                            | 解除               |
| ------------------- | ------------------------------------------------------------------ | --------------------------------------------------------------- | ------------------ |
| `DISCONNECTED`      | 交易时段 `wait_update` 30 秒无任何更新                             | 禁止新开仓；CRITICAL                                            | 连续 60 秒正常更新 |
| `DATA_STALE`        | 单品种交易时段 60 秒无报价更新                                     | 该品种禁止开仓                                                  | 恢复更新           |
| `ORDER_REJECT`      | 同品种连续 3 次废单                                                | 该品种当日禁止开仓；CRITICAL                                    | 次日自动解除       |
| `POSITION_MISMATCH` | 柜台持仓与本地状态不一致                                           | 全局禁止开仓；执行对账流程（`04-live-ops.md` §6.3）             | 对账完成           |
| `PRICE_SPIKE`       | 单根 1H 振幅 > 4 × ATR(1H,20)                                      | 该品种本根及下一根禁止开仓（回测同样执行）                      | 自动解除           |
| `ORDER_RATE`        | 单品种当日开仓报单 > 20 次或开仓撤单 > 20 次；平仓与止损委托不计数 | 该品种当日只允许平仓；平仓与止损不受限                          | 次日自动解除       |
| `EXCEPTION`         | 主循环未捕获异常                                                   | 写状态、告警后退出，由容器（或本机 `scripts/supervise.py`）重启 | 重启对账完成       |

### 4.9 风控层接口

`OrderIntent` 定义于 `00-overview.md` §2.6。

```python
@dataclass
class CheckResult:
    ok: bool
    reason: str | None
    margin_est: float
    risk_money: float

class Universe:
    def daily_screen(self, trading_day: int, equity_ref: float) -> dict[str, str]: ...   # 品种 → ACTIVE | WATCH | EXCLUDED，作用于下一交易日
    def reasons(self, product: str) -> list[str]: ...

class RiskEngine:
    def check(self, intent: OrderIntent) -> CheckResult: ...

class AccountGuard:
    state: str
    def on_tick(self, now: datetime) -> None: ...
    def nav(self) -> float: ...
    def drawdown(self) -> float: ...
    def equity_ref(self) -> float: ...                 # 最近一次日终计算的 E_ref（02 §4.4）

class StopManager:
    def on_fill(self, fill: Fill, intent: OrderIntent) -> PositionState: ...
    def on_price(self, product: str) -> None: ...
    def on_bar_close(self, bar: Bar) -> None: ...

class CircuitBreaker:
    def on_tick(self, now: datetime) -> None: ...
    def allow_open(self, product: str) -> bool: ...
```
