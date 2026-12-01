# 商品期货 CTA 系统 · 交易池与风控

> 前置阅读：`00-overview.md`（全局约束、架构、核心数据结构）。

## 4. 动态交易池过滤与资金风控引擎

### 4.1 候选品种池

合约乘数、最小变动价位、交易时段运行时一律以 `quote.volume_multiple`、`quote.price_tick`、`quote.trading_time` 为准。

| 品种     | 代码 | 交易所 | 乘数 | 板块     | 相关性簇 | 默认策略 |
| -------- | ---- | ------ | ---- | -------- | -------- | -------- |
| 玉米     | c    | DCE    | 10   | 农产品   | 玉米     | B、D     |
| 豆粕     | m    | DCE    | 10   | 农产品   | 蛋白粕   | B、D     |
| 菜粕     | RM   | CZCE   | 10   | 农产品   | 蛋白粕   | B、D     |
| 甲醇     | MA   | CZCE   | 10   | 能源化工 | 煤化工   | A、C     |
| PTA      | TA   | CZCE   | 5    | 能源化工 | 聚酯     | A、C     |
| PVC      | v    | DCE    | 5    | 能源化工 | 氯碱     | A、C、D  |
| 沥青     | bu   | SHFE   | 10   | 能源化工 | 油品     | A        |
| 螺纹钢   | rb   | SHFE   | 10   | 黑色建材 | 成材     | B、C     |
| 玻璃     | FG   | CZCE   | 20   | 黑色建材 | 玻璃纯碱 | A        |
| 纯碱     | SA   | CZCE   | 20   | 黑色建材 | 玻璃纯碱 | A        |
| 热卷     | hc   | SHFE   | 10   | 黑色建材 | 成材     | B        |
| 乙二醇   | eg   | DCE    | 10   | 能源化工 | 聚酯     | A、C     |
| 聚丙烯   | pp   | DCE    | 5    | 能源化工 | 烯烃     | B、C     |
| 塑料     | l    | DCE    | 5    | 能源化工 | 烯烃     | B        |
| 燃料油   | fu   | SHFE   | 10   | 能源化工 | 油品     | A        |
| 白糖     | SR   | CZCE   | 10   | 农产品   | 软商品   | B        |
| 玉米淀粉 | cs   | DCE    | 10   | 农产品   | 玉米     | B        |

前 10 个为核心池，后 7 个为扩展池；扩展池品种必须通过 `05-backtest-rollout.md` 的验证后才在 `universe.toml` 中启用。上述品种夜盘均于 23:00 收盘；调度层按 `quote.trading_time` 通用处理至 02:30 收盘的品种。

### 4.2 每日入池筛选

每个交易日 15:15 执行，结果写入 `state.json`，次一交易时段（当晚夜盘）生效。

| 序号 | 条件           | 阈值                                                                                | 不满足时                      |
| ---- | -------------- | ----------------------------------------------------------------------------------- | ----------------------------- |
| 1    | 主力合约可交易 | 非交割月前一个月，距最后交易日 > 30 个自然日                                        | 剔除                          |
| 2    | 单手保证金预估 | ≤ 5,000 元                                                                          | 剔除                          |
| 3    | 流动性         | 主力 20 日均成交量 ≥ 10 万手 且 持仓量 ≥ 10 万手                                    | 5–10 万手为观察，< 5 万手剔除 |
| 4    | 风险可行性     | `(2 × ATR(1H,20) + 2 × price_tick) × 乘数 + roundtrip_fee ≤ 550` 元                 | 观察（仅出信号不开仓）        |
| 5    | 价格颗粒度     | ATR(1H,20) / price_tick ≥ 6                                                         | 观察                          |
| 6    | 极端行情       | 近 3 个交易日无封板（定义见下）                                                     | 剔除 5 个交易日               |
| 7    | 数据完整       | 近 20 交易日无缺口、无可疑跳变                                                      | 观察                          |
| 8    | 最小开仓手数   | `quote.open_min_limit_order_volume ≤ 1` 且 `quote.open_min_market_order_volume ≤ 1` | 剔除                          |

输出三类状态：`ACTIVE`（可开仓）、`WATCH`（计算信号写入影子账本，不下单）、`EXCLUDED`。品种由 `ACTIVE` 降级时，已有持仓按原止损规则继续管理直至退出。

口径：

- 流动性取主连前 `liq_window_days` 个交易日日线的 `volume` 均值与最后一日 `close_oi`；ATR 取复权 1H；保证金与 `roundtrip_fee` 取真实价格（`01-data.md` §3.5 第 7 条）。
- 封板：一根 1H 的 `high == low`，且该价与涨跌停价相差 ≤ 1 跳。实盘涨跌停价取 `quote.upper_limit/lower_limit`；回测取 `该合约前一交易日真实收盘价 × (1 ± limit_pct)`。
- 回测逐日按本节规则用当时可得的数据重算交易池，结果作用于下一交易日；规则 1 的最后交易日取 `data/contracts.json` 的 `expire_datetime`；规则 8 在回测中视为通过。

单手保证金预估（按运行模式取值，结果乘以 `margin_markup`）：

| 模式              | 来源                                                                                                                                                                                                       | 说明                                                                                               |
| ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| `shadow` / `live` | `TqScenario(api, account=当前账户, positions=api.get_position(), init_balance=account.balance)` 中 `scenario_insert_order(symbol, "BUY", "OPEN", 1, last_price)` 前后 `scenario_get_account().margin` 之差 | 账户专属保证金率；首次查询同步阻塞，CTP 约每秒 1 个新合约，只在 15:15 日终任务中执行，不进入主循环 |
| 回退              | `quote.margin`                                                                                                                                                                                             | 每手保证金金额，不是比率；`TqScenario` 查询失败时使用并告警 WARN                                   |
| acktest        | 真实价格 × multiplier × broker_margin_rate[product] | 历史保证金率不可得，按配置估算并在报告中注明；禁止使用复权价 |

- `broker_margin_rate` 与 `margin_markup` 来自 `costs.toml`，按期货公司实际费率维护。
- 实盘每次成交后读取 `position.margin` 反推实际保证金率，写入 `config/costs_actual.toml` 并告警 INFO；冻结的 `costs.toml` 不修改（`00-overview.md` §1.6）。
- 交易所临时上调保证金（节假日、极端行情）后，次日入池筛选自动生效。

### 4.3 板块与相关性限额

| 规则           | 限额                                                       |
| -------------- | ---------------------------------------------------------- |
| 同一相关性簇   | 最多 1 个持仓                                              |
| 同一板块       | 最多 2 个持仓                                              |
| 同一板块同方向 | 最多 2 个持仓，且两者不得同属一簇                          |
| 相关性复核     | 每月计算 60 日日收益相关系数，> 0.7 的品种对自动并入同一簇 |

### 4.4 资金档位与净值单位

定投资金以净值单位记账，回撤与收益统计不受出入金干扰。

```text
初始：units = 30000，nav = 1.0
每日：nav = equity / units
入金 D（检测 account.deposit 增量）：units += D / nav_before_deposit
出金 W：units -= W / nav_before_withdraw
回撤：dd = 1 − nav / peak_nav
```

| 动态权益 E          | 最大持仓品种 | 单笔风险上限                                | 单手保证金红线 | 总保证金上限 |
| ------------------- | ------------ | ------------------------------------------- | -------------- | ------------ |
| E < 36,000          | 3            | min(600, 2%E)                               | 5,000          | 45%E         |
| 36,000 ≤ E < 60,000 | 4            | min(600, 2%E)                               | 5,000          | 45%E         |
| E ≥ 60,000          | 4            | min(600, 2%E)；上调须使用者先修改不可变约束 | 5,000；同左    | 45%E         |

档位由 `[position].max_products_tiers` 给出；实际上限 = min(档位上限, `CAUTION` 时 `caution_max_products`, `candidate.conditional` 时 `conditional_max_products`, overlay 的 `max_products_cap`)。

单品种 2 手等扩容方案默认关闭，开启前必须独立完成 `05-backtest-rollout.md` 的全部验证。

### 4.5 开仓前校验管线（RiskEngine）

校验按顺序执行，任一失败立即拒绝并记录 `reject_reason`。每通过一笔，组合的预计保证金与 Heat 立即更新，供同批次后续信号使用。

| 序号 | 校验               | 规则                                                                                                                        |
| ---- | ------------------ | --------------------------------------------------------------------------------------------------------------------------- |
| 1    | 系统状态           | `CircuitBreaker` 无激活熔断，`AccountGuard` 为 `NORMAL` 或 `CAUTION`，控制命令非 `PAUSE`                                    |
| 2    | 交易池             | 品种当日状态为 `ACTIVE`                                                                                                     |
| 3    | 品种锁             | 该品种无持仓、无在途订单、不在冷却期                                                                                        |
| 4    | 全局槽位           | 当前持仓数 < 实际上限（§4.4 末尾）                                                                                          |
| 5    | 策略槽位           | 该策略持仓数 < `max_slots`，且该策略 `allow_open = true`                                                                    |
| 6    | 板块限额           | 满足 §4.3                                                                                                                   |
| 7    | **单手保证金红线** | `margin_est ≤ 5,000`                                                                                                        |
| 8    | 总保证金           | `(已占用 + 在途冻结 + margin_est) / E ≤ 45%`，任何情况下 ≤ 50%                                                              |
| 9    | 单笔风险           | `risk_money ≤ R_max`（`NORMAL` 为 min(600, 2%E)，`CAUTION` 为 400）                                                         |
| 10   | 组合 Heat          | 未保本持仓风险之和 + 本笔 ≤ 8%E（`CAUTION` 为 5%E）                                                                         |
| 11   | 止损距离下限       | `stop_dist` ≥ 5 跳 且 ≥ 1.0 × ATR(1H,20)                                                                                    |
| 12   | 市场状态           | 处于 `quote.trading_time` 定义的交易时段且报价 10 秒内有更新；买一卖一价差 ≤ 2 跳；距涨跌停价 ≥ 2 × ATR；开盘 60 秒内不开仓。回测：前两项视为通过，涨跌停价按 §4.2 口径近似 |
| 13   | 换月窗口           | 新主力前一交易日日线 `close_oi` ≥ `roll_block_oi_ratio`（0.8）× 旧主力前一交易日日线 `close_oi` 时，不在旧合约开仓（回测与实盘同一口径，不用实时持仓量） |
| 14   | 节假日             | 本交易日与下一交易日之间的自然日差 − 1 ≥ `holiday_min_closed_days`（3）时，本交易日不开新仓                                  |
| 15   | 资金余量           | 开仓后 `account.available ≥ 50%E`（回测：E − 已占用保证金 − margin_est ≥ 50%E）                                             |

单笔风险金额：

```text
stop_distance = signal.stop_dist                            # §4.6 约束后的距离，点数
risk_money    = (stop_distance + slip_stop_ticks × price_tick) × multiplier + roundtrip_fee
roundtrip_fee = open_fee + max(close_fee, close_today_fee)  # 元/手，按真实价格计算（05-backtest-rollout.md §7.2）
```

单笔风险超限时直接放弃信号，不收窄止损去迁就预算。

### 4.6 持仓止损状态机（StopManager）

统一使用 ATR(1H, 20)（Wilder 平滑，复权 1H 序列）作为风险标尺，与信号周期无关。全部价格（entry、stop、MFE/MAE、触发判断）均为持仓合约的真实价格；ATR 点数不受复权平移影响。

```mermaid
stateDiagram-v2
    [*] --> PENDING_ENTRY: 开仓意图通过校验
    PENDING_ENTRY --> INITIAL: 成交，写入初始止损
    PENDING_ENTRY --> [*]: 超时/偏离放弃
    INITIAL --> BREAKEVEN: MFE ≥ 1.5R（1H 结算判定）
    BREAKEVEN --> TRAILING: 吊灯线 > 保本价
    INITIAL --> PENDING_EXIT: 触及止损 / 时间止损 / 策略退出 / 节前处理 / 风控强平
    BREAKEVEN --> PENDING_EXIT: 触及保本价 / 策略退出 / 风控强平
    TRAILING --> PENDING_EXIT: 触及吊灯线 / 策略退出 / 风控强平
    INITIAL --> ROLLING: 换月计划执行（04-live-ops.md §6.2）
    BREAKEVEN --> ROLLING: 换月计划执行
    TRAILING --> ROLLING: 换月计划执行
    ROLLING --> INITIAL: 新腿成交且 phase_before_roll = INITIAL
    ROLLING --> BREAKEVEN: 新腿成交且 phase_before_roll = BREAKEVEN
    ROLLING --> TRAILING: 新腿成交且 phase_before_roll = TRAILING
    ROLLING --> CLOSED: 新腿放弃（ROLL_ABORT）
    PENDING_EXIT --> CLOSED: 平仓成交
    CLOSED --> [*]: 写流水，进入冷却
```

| 规则       | 定义 |
| ---------- | ---- |
| 止损距离   | 策略给出原始止损 `stop_raw`（未给出时 `stop_raw = ref_price ∓ initial_atr_mult × ATR`）；`stop_dist = clip(|ref_price − stop_raw|, min_initial_atr_mult × ATR, initial_atr_mult × ATR)`，向上取整到跳，写入 `Signal.stop_dist` |
| 成交定止损 | 成交后 `initial_stop = fill_price − direction × stop_dist`；R = `stop_dist`。回测与实盘相同 |
| 入场根     | 成交所在的 1H 即参与止损检查与 MFE/MAE 统计（回测成交在开盘价，整根区间均晚于成交）；实盘该根的 MFE/MAE 取成交后 quote 的极值 |
| 1R 金额    | `r_money = (R + slip_stop_ticks × price_tick) × multiplier + roundtrip_fee` |
| 保本触发   | 持仓以来最有利价格（MFE，按已结算 1H 的 high/low）≥ entry ± 1.5R |
| 保本价     | 多头 `ceil_tick(entry + roundtrip_fee / multiplier + 1 × price_tick)`；空头 `floor_tick(entry − roundtrip_fee / multiplier − 1 × price_tick)` |
| 吊灯止盈   | 多头 `chandelier = floor_tick(mfe_price − 2.5 × max(ATR_now, 0.8 × ATR_entry))`，`mfe_price` 即开仓以来已结算 1H 最高价；空头对称（`ceil_tick`，开仓以来最低价） |
| 止损单调   | `stop = max(stop_prev, breakeven, chandelier)`（空头取 min），任何情况下不回退 |
| 时间止损   | `bars_held ≥ T` 且 MFE < 0.5R 时在该根结算离场；T 单位恒为 1H 根数，由策略参数表定义（`03-strategy.md` §5.3–§5.7） |
| bars_held  | 只对已结算且有成交的 1H 计数（无成交槽位不计），回测与实盘相同 |
| 节前处理   | 本交易日与下一交易日之间的自然日差 − 1 ≥ `holiday_min_closed_days` 时，本交易日 `holiday_exit_time`（14:50）`INITIAL` 状态持仓离场，`BREAKEVEN`/`TRAILING` 保留。回测以该交易日最后一根 1H 的收盘价 ∓ `slip_exit_ticks` 成交 |
| 冷却期     | 止损离场后同策略同品种 `cooldown_bars`（6）根 1H 内不再开仓 |

触发机制：

- 止损线在 1H 结算时更新，作用于下一根；触发基于实时价格判断：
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
    FLATTEN --> LOCKED: 全部平仓完成
    LOCKED --> CAUTION: 人工复位
```

`halt_trigger` 初始为 `halt_dd`（12%）。由 `HALT_NEW` 恢复到 `CAUTION` 时记录当时回撤 `dd_resume`，并置 `halt_trigger = max(halt_dd, dd_resume + halt_rearm_extra_dd)`；回撤 < `recover_dd` 回到 `NORMAL` 时 `halt_trigger` 复位为 `halt_dd`。`FLATTEN` 阈值 18% 始终按峰值净值绝对计算，不受 `halt_trigger` 影响。`halt_trigger`、`dd_resume` 写入 `state.json`。

| 状态       | 新开仓 | 持仓管理     | 参数                                                    |
| ---------- | ------ | ------------ | ------------------------------------------------------- |
| `NORMAL`   | 允许   | 正常         | 档位上限、R_max、Heat 8%                                |
| `CAUTION`  | 允许   | 正常         | 最多 2 个品种、R_max 400、Heat 5%、所有策略强制保守尺度 |
| `HALT_NEW` | 禁止   | 正常止损止盈 | 策略继续运行，信号写入影子账本                          |
| `FLATTEN`  | 禁止   | 全部平仓     | 平仓完成进入 `LOCKED`                                   |
| `LOCKED`   | 禁止   | 无持仓       | 人工复位后回到影子盘阶段验证                            |

附加规则：

| 规则         | 阈值                                                | 动作                                                |
| ------------ | --------------------------------------------------- | --------------------------------------------------- |
| 单日亏损     | 当日权益较 `pre_balance`（上一交易日结算权益，扣除当日出入金）下降 ≥ 3%；交易日从夜盘开始计 | 当日剩余时间禁止新开仓 |
| 策略连亏     | 同一策略连续 4 笔亏损                               | 该策略降为保守尺度                                  |
| 策略连亏     | 同一策略连续 6 笔亏损                               | 该策略暂停实盘，仅写影子账本；影子累计 ≥ +2R 后恢复 |
| 保证金风险度 | `account.risk_ratio` ≥ 60%                          | 禁止新开仓，CRITICAL 告警                           |
| 保证金风险度 | `account.risk_ratio` ≥ 80%                          | 按浮亏从大到小逐个平仓直至 < 60%                    |

回测中 `pre_balance` 取上一交易日最后一根 1H 结算后的权益，`risk_ratio = 已占用保证金 / 权益`。

### 4.8 异常熔断（CircuitBreaker）

| 熔断类型            | 触发条件                               | 动作                                                | 解除               |
| ------------------- | -------------------------------------- | --------------------------------------------------- | ------------------ |
| `DISCONNECTED`      | 交易时段 `wait_update` 30 秒无任何更新 | 禁止新开仓；CRITICAL                                | 连续 60 秒正常更新 |
| `DATA_STALE`        | 单品种交易时段 60 秒无报价更新         | 该品种禁止开仓                                      | 恢复更新           |
| `ORDER_REJECT`      | 同品种连续 3 次废单                    | 该品种当日禁止开仓；CRITICAL                        | 次日自动解除       |
| `POSITION_MISMATCH` | 柜台持仓与本地状态不一致               | 全局禁止开仓；执行对账流程（`04-live-ops.md` §6.3） | 对账完成           |
| `PRICE_SPIKE`       | 单根 1H 振幅 > 4 × ATR                 | 该品种本根及下一根禁止开仓（回测同样执行）          | 自动解除           |
| `ORDER_RATE`        | 单品种当日开仓报单 > 20 次或开仓撤单 > 20 次；平仓与止损委托不计数 | 该品种当日只允许平仓；平仓与止损不受限 | 次日自动解除 |
| `EXCEPTION`         | 主循环未捕获异常                       | 写状态、告警后退出，由容器（或本机 `scripts/supervise.py`）重启 | 重启对账完成 |

### 4.9 风控层接口

`OrderIntent` 定义于 `00-overview.md` §2.6。

```python
@dataclass
class CheckResult:
    ok: bool
    reason: str | None
    margin_est: float
    risk_money: float

class RiskEngine:
    def check(self, intent: OrderIntent) -> CheckResult: ...

class AccountGuard:
    state: str
    def on_tick(self, now: datetime) -> None: ...
    def nav(self) -> float: ...
    def drawdown(self) -> float: ...

class StopManager:
    def on_fill(self, fill: Fill, intent: OrderIntent) -> PositionState: ...
    def on_price(self, product: str) -> None: ...
    def on_bar_close(self, bar: Bar) -> None: ...

class CircuitBreaker:
    def on_tick(self, now: datetime) -> None: ...
    def allow_open(self, product: str) -> bool: ...
```
