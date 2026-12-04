# 商品期货 CTA 系统 · 多策略引擎

> 前置阅读：`00-overview.md`（全局约束、架构、核心数据结构）。

## 5. 多策略引擎与信号过滤设计

### 5.1 策略接口

`Bar`、`Signal`、`PositionState` 定义于 `00-overview.md` §2.6。

```python
class Strategy(ABC):
    name: str
    params: dict                  # 由 scale 从配置加载
    risk_period: str              # "1h" | "h4"，取自配置，决定风险标尺（02-risk.md §4.6）
    @abstractmethod
    def warmup_bars(self) -> dict[str, int]: ...          # 各周期所需最少已结算根数，如 {"1h": 300, "h4": 200, "1d": 120}
    @abstractmethod
    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Signal]: ...
    def on_day_end(self, ctx: StrategyContext, trading_day: int) -> None: ...   # 日终计算（E 排名、I 展期判定），默认无操作
    def on_position_closed(self, pos: PositionState) -> None: ...
    def snapshot(self) -> dict: ...                       # 持久化内部状态
    def restore(self, data: dict) -> None: ...
```

`StrategyContext` 定义于 `00-overview.md` §2.6，提供只读访问：复权 K 线（1H/H4/1D，只含已结算 K 线）、指标缓存、日线方向、当日交易池、预热状态、该策略在该品种的持仓（如有）、期限结构、风险标尺 ATR、所交易具体合约的最小变动价位（供 `stop_dist` 取整）。策略不直接下单、不读写账户。阶梯止损由策略 G 在 `ENTRY` 信号中给出 `Signal.ladder_step`，之后由 StopManager 计算与更新（`02-risk.md` §4.6），策略不参与持仓期间的止损计算。在 `on_day_end(ctx, d)` 中，`ctx.regime()`、`ctx.term()`、`ctx.adx_d()` 返回的是包含交易日 d 的日终结果（d 最后一根 1H 结算后已可计算）；在 `on_bar` 中返回的是前一交易日的日终结果。

全部策略共用的口径：

- **作用范围**：全部策略作用于当日 `ACTIVE` 且已预热的品种（`ctx.active_products()`、`ctx.warmed()`），不设品种白名单，全池共用一组参数。`WATCH` 品种的信号写入影子账本。
- **预热**：`warmup_bars()` 必须覆盖策略用到的全部窗口（含 `atr_sma_len`、BBW 分位窗口、日线 EMA60 + 斜率回看、`vol_ratio` 的 20 个交易日）；数据不足时 `ctx.warmed()` 为假，策略不产生 `ENTRY`。预热由历史数据完成，不占用可交易区间（`05-backtest-rollout.md` §7.1）。
- 策略内部阈值中的 ATR = 信号周期的 ATR(20)（Wilder）；止损距离、R、风控一律用风险标尺 `ATR(risk_period, 20)`。
- `vol_ratio` 按 `01-data.md` §3.6 计算，调用 `ctx.vol_ratio(product, period)`；H4 信号用 H4 槽位（夜盘段/上午段/下午段）代替 1H 槽位，公式不变。
- 时间止损 T 的单位恒为 1H 根数（`02-risk.md` §4.6）。
- 原始止损 `stop_raw` 由策略给出，距离约束与取整统一由 `02-risk.md` §4.6"止损距离"执行，策略内不得自行截断。下文 `ATR_r` = `ATR(risk_period, 20)`，`initial_atr_mult` 取 `settings.toml [stops]`。
- 平今规避统一按 `02-risk.md` §4.6"平今规避"执行（策略退出与时间止损当日开仓不当日平），各策略不再单独规定。
- 窗口 `[t−N … t−1]` 不含当前 K 线；未写明的窗口均含当前 K 线 t。所有窗口只用已结算 K 线。
- 价格比较均在复权序列上进行；比率类分母用真实价格（`01-data.md` §3.5 第 7 条）。
- Regime 读取的是前一交易日日终结果（`01-data.md` §3.6），参数 `regime` 的取值：`same` = 多头要求 `UP`、空头要求 `DOWN`；`not_against` = 多头要求 ≠ `DOWN`、空头要求 ≠ `UP`；`off` = 不过滤。
- 日终类输入（Regime、ADX_d、展期收益 ry、E 的排名、交易池）一律在交易日 d 最后一根 1H 结算后计算，作用于 d 之后第一个交易日（含其夜盘）的全部 K 线。
  周排名边界用 `ctx.next_trading_day()` 判断：下一交易日属于不同 ISO 周时，交易日 d 即本周最后一个交易日。
  `on_day_end(ctx, d)` 中 `ctx.regime()`、`ctx.adx_d()`、`ctx.term()` 返回包含交易日 d 的日终结果，`on_bar` 中返回前一交易日日终结果。

通用信号状态机（各策略在此基础上细化）：

```mermaid
stateDiagram-v2
    [*] --> GATED
    GATED --> IDLE: 环境过滤通过
    IDLE --> ARMED: 形态条件满足
    ARMED --> IDLE: 条件失效
    ARMED --> TRIGGERED: 收盘确认触发
    TRIGGERED --> IN_POSITION: 组合层接受且成交
    TRIGGERED --> IDLE: 被组合层或风控拒绝
    IN_POSITION --> COOLDOWN: 平仓
    COOLDOWN --> IDLE: 冷却结束
    IDLE --> GATED: 环境过滤失效
    ARMED --> GATED: 环境过滤失效
```

### 5.2 日线方向判定（Regime）

所有策略共享，交易日 d 日终（d 最后一根 1H 结算后）计算，作用于 d 之后第一个交易日的全部 K 线，结果为 `UP` / `DOWN` / `FLAT`。日线由复权 1H 合成（`01-data.md` §3.6）。

```text
slope = (EMA20_d[t] − EMA20_d[t−5]) / ATR_d(20)[t]
UP    : slope ≥  θ 且 close_d > EMA60_d
DOWN  : slope ≤ −θ 且 close_d < EMA60_d
FLAT  : 其他
附加输出：ADX_d(14)
```

θ 由策略尺度决定（见各策略参数表），Regime 模块按需为每个 θ 输出结果。EMA60_d 与斜率回看合计需要约 65 个交易日的日线才有效，这部分必须由样本区间之前的历史预热（`05-backtest-rollout.md` §7.1）。

### 5.3 策略 A：波动率自适应通道突破

目标：捕捉高弹性品种的大波段趋势。风险标尺 1H。

逻辑（信号周期按尺度为 1H 或 H4，多头为例，空头对称）：

1. 波动率闸门：`ATR(20) ≥ k_atr × SMA(ATR(20), atr_sma_len=100)`，否则 `GATED`。
2. 日线方向：按参数 `regime` 与 θ 过滤（保守 `same`、正常 `not_against`、激进 `off`）。
3. 通道：`upper = max(high[t−N … t−1])`，`lower = min(low[t−N … t−1])`，`mid = (upper + lower) / 2`。
4. 突破确认：`close[t] ≥ upper + δ × ATR`。
5. 假突破过滤：
   - 量能：`vol_ratio[t] ≥ m_vol`。
   - 持仓（`oi_filter = true` 时）：`ΔOI = close_oi[t] − close_oi[t−oi_lookback]`，要求 `ΔOI ≥ oi_min × SMA(|ΔOI_1|, oi_sma_len)`。`ΔOI` 只在 `contract[t−oi_lookback … t]` 相同时有效；`SMA(|ΔOI_1|, 20)` 只取与 `contract[t]` 相同的样本，不足 20 个为 NaN。跨越换月或 NaN 时过滤不通过。
6. 原始止损：`stop_raw = max(ref − initial_atr_mult × ATR_r, mid)`（通道中轨与 `initial_atr_mult × ATR_r` 中离入场价较近者），再按 §5.1 统一约束。
7. 策略退出：无额外退出，交由统一止损。
8. 冷却：退出后需出现一根 `close < upper`（多头；空头为 `close > lower`）后才可再次 `ARMED`。
9. score：`min(1, (close − upper) / ATR) × 0.5 + min(1, vol_ratio / 2) × 0.5`。

| 参数       | 保守            | 正常          | 激进    |
| ---------- | --------------- | ------------- | ------- |
| 信号周期   | H4              | 1H            | 1H      |
| 通道长度 N | 20（H4）        | 40            | 24      |
| `k_atr`    | 1.2             | 1.1           | 1.0     |
| 突破幅度 δ | 0.3 ATR         | 0.2 ATR       | 0.1 ATR |
| `m_vol`    | 1.5             | 1.3           | 1.1     |
| `oi_min`   | 0.5（必须增仓） | 0（持仓不减） | 关闭    |
| 日线方向   | 必须同向        | 不得逆向      | 关闭    |
| 日线斜率 θ | 0.6             | 0.4           | 0.25    |
| 时间止损 T | 18              | 24            | 36      |

可调参数（`05-backtest-rollout.md` §7.4 扰动对象）：N、`k_atr`、δ、`m_vol`。

### 5.4 策略 B：多周期趋势共振与均线回调

目标：以窄止损在趋势回调处入场，获得高 R 倍数盈利。风险标尺 1H。

逻辑（1H，多头为例，空头对称）：

1. 日线闸门：Regime = `UP`；`FLAT` 时 `GATED`；`DOWN` 时 `GATED`。
2. 1H 趋势：`EMA20_1h > EMA60_1h`。
3. 回踩区间：参照线 `ref_line` 为 EMA20_1h（参照为 `ema20_or_boll` 时，对 EMA20_1h 或 BOLL(20,2) 中轨任一满足即可）。`low[t] ≤ ref_line + 0.3 × ATR` 且 `low[t] ≥ ref_line − p × ATR` 时进入 `ARMED`，并记录 `swing_high` = 进入 `ARMED` 前最近 `swing_lookback`（20）根的最高 high。`ARMED` 期间出现 `close < EMA60_1h` 或 `swing_high − low[t] > 2 × ATR` 时回到 `IDLE`。
4. 企稳确认：`ARMED` 后（含进入 `ARMED` 的那根）W 根内出现 `close > EMA20_1h` 且 `close > open`，且（`break_prev_high = true` 时）`close > high[t−1]` → `TRIGGERED`；W 根内未出现则回到 `IDLE`。
5. 原始止损：`stop_raw = ARMED 以来最低 low − 0.25 × ATR`，再按 §5.1 统一约束。
6. 每段日线趋势最多入场次数：保守 1、正常 2、激进 3；Regime 由 `UP` 变为非 `UP` 时计数清零。
7. 策略退出：持仓期间 Regime 变为 `FLAT` 或反向时，在 Regime 生效后的第一根 1H 结算时发出 `EXIT`。
8. score：`min(1, |slope| / (2θ))`。

| 参数             | 保守    | 正常                     | 激进               |
| ---------------- | ------- | ------------------------ | ------------------ |
| 日线斜率 θ       | 0.6     | 0.4                      | 0.25               |
| 回踩下沿 p       | 0.3 ATR | 0.5 ATR                  | 0.8 ATR            |
| 回踩参照         | EMA20   | EMA20 或 BOLL(20,2) 中轨 | EMA20 或 BOLL 中轨 |
| 确认窗口 W       | 3       | 4                        | 6                  |
| 突破前高确认     | 必须    | 必须                     | 不要求             |
| 单段趋势入场次数 | 1       | 2                        | 3                  |
| 时间止损 T       | 18      | 24                       | 36                 |

可调参数：θ、p、W。

### 5.5 策略 C：波动收缩突破

目标：捕捉横盘压缩结束后的趋势启动段，与策略 A（要求波动率已放大）形成时序互补。风险标尺 1H。

逻辑（1H）：

1. 压缩识别：`BBW = (BOLL_up − BOLL_dn) / (BOLL_mid − adj[t])`（BOLL(20,2)，分母为真实价格），`rank[t]` = `BBW[t]` 在 `BBW[t−249 … t]` 中的分位（0~1）。`rank ≤ q` 连续 ≥ L 根时进入 `ARMED`，`box_high`、`box_low` 取这段连续压缩期间的最高 high、最低 low（进入 `ARMED` 后若压缩延续则继续更新）。
2. 触发：`close > box_high + 0.2 × ATR`（多）或 `close < box_low − 0.2 × ATR`（空）。
3. 量能：`vol_ratio ≥ 1.2`。
4. 日线方向：按参数 `regime` 与 θ 过滤。
5. 原始止损：多头 `stop_raw = max(box_low, ref − initial_atr_mult × ATR_r)`，空头 `stop_raw = min(box_high, ref + initial_atr_mult × ATR_r)`，再按 §5.1 统一约束。
6. 失效：`rank > q + 0.2` 且未触发，回到 `IDLE`。
7. score：`min(1, 突破幅度 / ATR) × 0.5 + min(1, vol_ratio / 2) × 0.5`，突破幅度 = `close − box_high`（多）或 `box_low − close`（空）。

| 参数       | 保守     | 正常     | 激进 |
| ---------- | -------- | -------- | ---- |
| BBW 分位 q | 15%      | 20%      | 30%  |
| 最短压缩 L | 8        | 6        | 4    |
| 日线方向   | 必须同向 | 不得逆向 | 关闭 |
| 日线斜率 θ | 0.6      | 0.4      | 0.25 |
| 时间止损 T | 18       | 24       | 36   |

可调参数：q、L。

### 5.6 策略 D：震荡区间均值回归

目标：在趋势策略失效的横盘期贡献正收益，平滑组合曲线。仅在日线 `FLAT` 环境运行，与策略 B 的闸门严格互补。风险标尺 1H。

逻辑（1H，多头为例，空头对称）：

1. 环境闸门：Regime(θ = 0.4) = `FLAT` 且 `ADX_d(14) < adx_max`。
2. 超卖：`close < BOLL_dn(20, σ)` 且 `RSI(14) < rsi_long`（空头：`close > BOLL_up` 且 `RSI > rsi_short`），进入 `ARMED`。
3. 触发：`ARMED` 后的 t+1 … t+3 中任一根收盘重新回到 `BOLL_dn` 之上 → `TRIGGERED`；3 根内未出现则回到 `IDLE`。
4. 原始止损：`stop_raw = ARMED 以来最低 low − 0.25 × ATR`，再按 §5.1 统一约束。
5. 止盈：某根 1H `high ≥ BOLL_mid`，或该根收盘浮盈 ≥ 1.2R，在该根结算时发出 `EXIT`。
6. 环境退出：`ADX_d > adx_max + 5` 或 Regime 转为 `UP`/`DOWN` 生效后的第一根 1H 结算时发出 `EXIT`。
7. 平今规避：按 §5.1 的统一规则（`02-risk.md` §4.6）。
8. score：`clip((BOLL_mid − close) / (BOLL_mid − BOLL_dn), 0, 1)`（空头对称）。

| 参数              | 保守    | 正常    | 激进    |
| ----------------- | ------- | ------- | ------- |
| 布林带 σ          | 2.5     | 2.2     | 2.0     |
| RSI 阈值（多/空） | 20 / 80 | 25 / 75 | 30 / 70 |
| `adx_max`         | 18      | 20      | 22      |
| 时间止损 T        | 12      | 18      | 24      |

可调参数：σ、RSI 多头阈值（空头阈值 = 100 − 多头阈值联动）、`adx_max`。

验收标准与趋势类不同，见 `05-backtest-rollout.md` §7.5。

### 5.7 策略 E：横截面动量轮动

目标：按相对强弱在交易池内选出最强与最弱品种，捕捉板块轮动。依据：Miffre & Rallis (2007) 对商品期货动量的检验；Asness, Moskowitz & Pedersen (2013) "Value and Momentum Everywhere"。风险标尺 H4。

启用条件：排名日当日 `ACTIVE` 品种 ≥ `min_active`（15）。不满足时该周不产生新候选，已有持仓按规则管理。研究期内满足该条件的周数占比写入数据报告与 R-E 预登记，占比过低时 R-E 大概率因笔数不足判 failed。

逻辑：

1. 排名：每周最后一个交易日（下一交易日属于不同 ISO 周）日终计算 `mom = ret(L 日) / (std(日收益, L 日) × √L)`（L 日收益的 z 值，量纲不随 L 变化）（日收益用真实价格，换月日用新合约当日相对新合约前一日），只对当日 `ACTIVE` 品种排名。
2. 候选：多头取排名前 K 且 `mom > mom_min`、`close_d > EMA60_d`；空头取排名后 K 且 `mom < −mom_min`、`close_d < EMA60_d`。候选在下一周有效。
3. 入场：候选有效期内出现首根 1H 收盘位于 `EMA20_1h` 顺势一侧且收阳（多）/收阴（空）时触发。
4. 原始止损：`stop_raw = ref ∓ initial_atr_mult × ATR_r`，再按 §5.1 统一约束。
5. 策略退出：下次排名中跌出前 2K（多）或后 2K（空）时，下一交易日首根 1H 结算发出 `EXIT`。
6. score：`min(1, |mom| / 2)`。

| 参数                   | 保守 | 正常 | 激进 |
| ---------------------- | ---- | ---- | ---- |
| 回看 L（交易日）       | 60   | 40   | 20   |
| 每侧候选 K             | 1    | 2    | 2    |
| 绝对动量门槛 `mom_min` | 0.5  | 0.3  | 0    |
| 时间止损 T             | 48   | 60   | 72   |

可调参数：L、`mom_min`。

### 5.8 策略 G：双均线趋势过滤 + 阶梯动量跟踪

目标：用经典双均线趋势跟踪捕捉中期趋势，在趋势重新加速的交叉点入场，用阶梯止损分段锁定利润。依据：Moskowitz, Ooi & Pedersen (2012) "Time Series Momentum"；Hurst, Ooi & Pedersen (2017) "A Century of Evidence on Trend-Following Investing"。风险标尺 H4（止损宽于 1H 策略，持仓更长）。

逻辑（信号周期按尺度为 H4 或 1H，多头为例，空头对称；EMA、ATR、动量均在信号周期上计算）：

1. 日线方向：按参数 `regime` 与 θ 过滤。
2. 均线结构：`EMA_f > EMA_s` 且 `EMA_s[t] > EMA_s[t − ema_slope_lookback]`（慢线向上）。
3. 交叉事件：`EMA_f` 上穿 `EMA_s` 发生在最近 `cross_window` 根内（含 t）→ `ARMED`，记录交叉所在根 `t_x`。`ARMED` 期间 `EMA_f < EMA_s` 回到 `IDLE`；超出 `cross_window` 未触发回到 `IDLE`。
4. 动量确认：`mom = (close[t] − close[t − f]) / ATR` ≥ m 且 `close[t] > EMA_f[t]` → `TRIGGERED`。
5. 原始止损：`stop_raw = min(low[t_x … t]) − stop_buffer_atr × ATR_r`，再按 §5.1 统一约束。
6. 阶梯止损：`ENTRY` 信号写入 `ladder_step = step × ATR_r`，之后由 StopManager 按 `02-risk.md` §4.6"阶梯止损"计算，只在保本之后生效。
7. 策略退出：`EMA_f` 下穿 `EMA_s`（信号周期结算时）发出 `EXIT`；当日开仓的按 §5.1 平今规避延后。
8. 冷却：退出后需出现新的交叉事件才可再次 `ARMED`。
9. score：`min(1, mom / (2m)) × 0.5 + min(1, |slope_d| / (2 × 0.4)) × 0.5`（`slope_d` 为 §5.2 的日线斜率）。

| 参数                        | 保守     | 正常     | 激进    |
| --------------------------- | -------- | -------- | ------- |
| 信号周期                    | H4       | 1H       | 1H      |
| 快 / 慢 EMA（f / s）        | 10 / 30  | 20 / 60  | 12 / 36 |
| 动量门槛 m（ATR）           | 1.0      | 0.8      | 0.5     |
| 阶梯步长 step（ATR）        | 1.5      | 1.2      | 1.0     |
| 交叉有效窗口 `cross_window` | 3        | 4        | 6       |
| 日线方向                    | 必须同向 | 不得逆向 | 关闭    |
| 日线斜率 θ                  | 0.6      | 0.4      | 0.25    |
| 时间止损 T（1H 根数）       | 48       | 60       | 72      |

可调参数：f、s、m、step。

### 5.9 策略 I：期限结构展期顺势（Carry）

目标：做多现货升水（backwardation）、做空期货升水（contango）的品种，获取展期收益，并要求日线方向不相反。依据：Erb & Harvey (2006)；Gorton, Hayashi & Rouwenhorst (2013)；Koijen, Moskowitz, Pedersen & Vrugt (2018) "Carry"。风险标尺 H4。

逻辑（多头为例，空头对称）：

1. 日终判定（`on_day_end`）：按 §5.11 计算 `ry`（`ctx.term()`，包含当日收盘）；流动性保护不满足时当日无候选。`ry ≥ θ_c` 连续 `confirm_days`（2）个交易日 → 多头候选，有效期 `entry_window` 个交易日（按 `ctx.next_trading_day()` 后的交易日计数）。
2. 日线方向：按参数 `regime` 与 θ 过滤。
3. 1H 择时：候选有效期内，`low[t] ≤ EMA20_1h + pullback_upper_atr × ATR` 之后出现 `close > EMA20_1h` 且 `close > open` → `TRIGGERED`；有效期内未触发则候选失效。
4. 原始止损：`stop_raw = ref − initial_atr_mult × ATR_r`，再按 §5.1 统一约束。
5. 策略退出：日终 `ry < θ_c × exit_ratio`，或 Regime 转为与持仓方向相反 → 下一交易日首根 1H 结算发出 `EXIT`。
6. 换月：持仓换月按 `04-live-ops.md` §6.2；换月后 `ry` 以新主力与其次主力重新计算。
7. score：`min(1, |ry| / (2 × θ_c))`。
8. 期限结构过滤 F 对 I 恒不启用（`term_filter = "off"`）。

| 参数                  | 保守     | 正常     | 激进 |
| --------------------- | -------- | -------- | ---- |
| 展期门槛 θ_c（年化）  | 15%      | 10%      | 6%   |
| 退出比例 `exit_ratio` | 0.5      | 0.5      | 0.3  |
| 候选有效期（交易日）  | 3        | 5        | 5    |
| 日线方向              | 必须同向 | 不得逆向 | 关闭 |
| 日线斜率 θ            | 0.6      | 0.4      | 0.25 |
| 时间止损 T（1H 根数） | 60       | 72       | 96   |

可调参数：θ_c、`exit_ratio`。I 依赖每个交易日的次主力日线，原始快照必须包含（`01-data.md` §3.10 第 4 条）。

### 5.10 策略 K：肯特纳假突破反向

目标：在震荡环境中收割"刺破前期极值后迅速收回"的假突破，止损放在假突破极值外，风险小且明确。依据：Raschke & Connors (1995) _Street Smarts_ 的 Turtle Soup 形态与 ATR 版 Keltner 通道；属于实战经验类方法，学术证据弱于 E、G、I，必须靠样本外验证。风险标尺 1H。

逻辑（1H，多头为例，空头对称）：

1. 环境：`env = flat` 时要求 Regime(θ = 0.4) = `FLAT` 且 `ADX_d(14) < adx_max`；`env = flat_or_with_trend` 时另允许 Regime 与入场方向相同（多头 `UP`，即顺日线趋势收割逆向假突破）。
2. Keltner：`mid = EMA(kc_len = 20)`，`up = mid + k × ATR`，`dn = mid − k × ATR`。
3. 假突破：在 `[t − W + 1 … t]` 中存在一根 j，满足 `low[j] < dn[j]` 且 `low[j] < min(low[j − N … j − 1])` → `ARMED`；记录 `prior_low = min(low[j − N … j − 1])`、`ext` = 从 j 起的最低 low。
4. 触发：`close[t] > dn[t]` 且 `close[t] > prior_low` → `TRIGGERED`；W 根内未收回则回到 `IDLE`。
5. 原始止损：`stop_raw = ext − stop_buffer_atr × ATR_r`，再按 §5.1 统一约束。
6. 止盈：某根 1H `high ≥ mid`，或该根收盘浮盈 ≥ `tp_r`（1.2）R，在该根结算时发出 `EXIT`；平今规避按 §5.1 统一规则。
7. 环境退出：`ADX_d > adx_max + adx_exit_add`，或 Regime 转为与持仓方向相反，生效后的第一根 1H 结算时发出 `EXIT`。
8. score：`clip((mid − close) / (mid − dn), 0, 1) × 0.5 + clip((prior_low − ext) / ATR, 0, 1) × 0.5`。

| 参数           | 保守 | 正常 | 激进              |
| -------------- | ---- | ---- | ----------------- |
| Keltner 倍数 k | 2.0  | 1.8  | 1.5               |
| 前期极值长度 N | 30   | 20   | 12                |
| 收回窗口 W     | 1    | 2    | 3                 |
| `adx_max`      | 18   | 20   | 24                |
| 环境 `env`     | FLAT | FLAT | FLAT 或顺日线趋势 |
| 时间止损 T     | 12   | 18   | 24                |

可调参数：k、N、W、`adx_max`。K 与 D 同属 FLAT 环境的反转类，信号会相关；是否同时纳入组合由组合检验判定（`05-backtest-rollout.md` §7.5 D 类"组合贡献"）。

### 5.11 期限结构过滤 F

作为可选过滤器挂接在任一策略之后（I 除外），不独立产生信号。

```text
ry = (P_main − P_next) / P_next × 365 / days_between_expiry      # 年化展期收益
ry ≥ +θ_ry：现货升水结构，空头信号按 mode 处理
ry ≤ −θ_ry：期货升水结构，多头信号按 mode 处理
mode = "veto"   直接拒绝
mode = "damp"   score × 0.5
θ_ry 默认 8%
```

- 次主力：到期日晚于主力的合约中，前一交易日持仓量最大的合约。
- 价格：主力与次主力前一交易日的日线收盘价；历史期限结构由各具体合约日线复原，可用于回测。
- 流动性保护：次主力前一交易日成交量 < 主力成交量 × `min_next_volume_ratio`（默认 0.10），或次主力前一交易日无成交时，当日该品种不使用期限结构（F 不否决、不降权；I 不产生候选），记录原因。FG、SA、v 等资金集中在 1/5/9 月的品种，次主力常因成交稀少而收盘价失真，由此规则排除。

### 5.12 策略总览

| 策略 | 类型             | 信号周期          | 风险标尺 | 日线环境           | 槽位上限 | 优先级 | 研究批次 | 验收类别 |
| ---- | ---------------- | ----------------- | -------- | ------------------ | -------- | ------ | -------- | -------- |
| B    | 趋势回调         | 1H                | 1H       | UP/DOWN            | 2        | 1      | 1        | 趋势类   |
| A    | 通道突破         | 1H / H4           | 1H       | 按尺度             | 2        | 2      | 1        | 趋势类   |
| G    | 双均线 + 阶梯    | 1H / H4           | H4       | 按尺度             | 2        | 3      | 1        | 趋势类   |
| C    | 压缩突破         | 1H                | 1H       | 按尺度             | 1        | 4      | 2        | 趋势类   |
| I    | 期限结构展期     | 1D 判定 + 1H 择时 | H4       | 按尺度             | 1        | 5      | 2        | 趋势类   |
| E    | 横截面动量       | 1D 排名 + 1H 择时 | H4       | 绝对动量           | 2        | 6      | 2        | 趋势类   |
| K    | 肯特纳假突破反向 | 1H                | 1H       | FLAT（激进可顺势） | 1        | 7      | 3        | D 类     |
| D    | 均值回归         | 1H                | 1H       | FLAT               | 1        | 8      | 3        | D 类     |

全部策略作用于当日 `ACTIVE` 品种，不设品种白名单。"研究批次"是研究阶段逐批检验的顺序（`05-backtest-rollout.md` §7.6 P1）；"验收类别"对应 §7.5 的门槛组。

### 5.13 信号仲裁与仓位互斥（Portfolio）

信号按结算时刻成批处理。每个 K 线槽位在理论结束时间 + 3 秒统一结算（`01-data.md` §3.8），该时刻结束的所有品种在同一批内计算信号并仲裁，不等待各品种的下一笔成交，因此不存在因迟到而被丢弃的信号。本槽位无成交的品种在该批不产生新信号。

1. **先退出后开仓**：先执行全部 `EXIT` 信号释放槽位。
2. **品种锁**：品种被某策略持有时，其他策略对该品种的 `ENTRY` 与 `EXIT` 一律忽略并记录；仅持有者策略、`StopManager` 与 `AccountGuard` 可以平仓。
3. **同品种冲突**：同一品种同批出现方向相反的 `ENTRY`，全部丢弃；方向相同的保留优先级最高的一条。
4. **反向信号不反手**：持仓期间出现反向信号不触发反手，只记录；平仓并度过冷却期后才能按新信号开仓。
5. **排序**：`rank = (priority_base − priority) × priority_weight + score × score_weight`（默认 `(9 − priority) × 0.2 + score × 0.8`，`settings.toml [portfolio]`），并列时按 `risk_money` 小者优先，再按 `margin_est` 小者优先，再按品种代码字典序（保证确定性）。
6. **逐笔校验**：按排序依次送入 `RiskEngine.check`，通过即占用槽位、保证金与 Heat。
7. **被拒信号**：写入影子账本，用于统计因风控过滤错失的收益，并供 `02-risk.md` §4.7 的恢复规则使用。

```python
class Portfolio:
    def arbitrate(self, signals: list[Signal]) -> list[OrderIntent]: ...
    def owner(self, product: str) -> str | None: ...
    def slots_used(self, strategy: str | None = None) -> int: ...
```

### 5.14 尺度切换规则

- 每个策略在配置中指定默认尺度，实盘默认使用研究阶段选出的尺度（通常为正常）。最后一折选中激进尺度时，冻结、留出集、模拟、影子盘与实盘一律使用正常尺度，并以正常尺度验收（`05-backtest-rollout.md` §7.4 第 2 条），激进尺度只能按本节第 4 条另行启用。
- `AccountGuard` 处于 `CAUTION`、或冻结候选 `candidate.conditional = true` 时，所有策略强制使用保守尺度；overlay 的 `max_scale` 只能把尺度向保守方向限制。
- 单策略连续 4 笔亏损时该策略降为保守尺度，账户净值（`peak_nav`）创新高后恢复默认尺度（`02-risk.md` §4.7）。
- 激进尺度仅在以下条件同时满足时允许启用：账户净值处于近 60 交易日新高、实盘运行 ≥ 3 个月、该策略激进尺度样本外通过验收。
- 尺度切换只影响新信号，不改变已有持仓的止损参数。
- 尺度切换（含 Walk-Forward 折边界、`CAUTION`、连亏降档）只替换参数，不重置策略内部状态（B 的单段入场计数、A 的冷却标记、C 的压缩段、G 的交叉事件、I 与 E 的候选）；状态中依赖参数的量（如 C 的 `rank ≤ q`）在下一根 K 线按新参数重新判定。
- 回测报告每个策略"实际使用尺度"的时间占比与笔数占比（强制保守会覆盖逐折选中的尺度）。
