# 商品期货 CTA 系统 · 数据层

> 前置阅读：`00-overview.md`（全局约束、架构、核心数据结构）。

## 3. 数据层设计

### 3.1 免费版接口边界

| 用途            | 允许使用的接口                                                                                                             | 禁止                                 |
| --------------- | -------------------------------------------------------------------------------------------------------------------------- | ------------------------------------ |
| 历史与实时 K 线 | `api.get_kline_serial(symbol, duration, data_length=8000)`                                                                 | `get_kline_data_series`              |
| 实时行情        | `api.get_quote(symbol)`                                                                                                    | `get_tick_data_series`               |
| 主连映射        | `api.query_cont_quotes()`、`api.query_his_cont_quotes(symbol, n)`、`quote.underlying_symbol`                               | `DataDownloader`                     |
| 合约查询        | `api.query_quotes(...)`、`api.query_symbol_info(...)`（含已下市合约的 `expire_datetime`、`price_tick`、`volume_multiple`） | —                                    |
| 品种发现        | `api.query_quotes(ins_class="CONT", exchange_id=...)`（各交易所主连 `KQ.m@`）、`api.query_cont_quotes(exchange_id=...)`、`query_symbol_info`（§3.10） | 用 `expired=False` 过滤历史合约 |
| 交易日历        | `api.get_trading_calendar(start_dt, end_dt)`                                                                               | —                                    |
| 交易时段        | `quote.trading_time`（`day` / `night` 时段列表）+ 交易日历                                                                 | `get_trading_status`（本项目不使用） |
| 账户与持仓      | `api.get_account()`、`api.get_position()`、`api.get_order()`、`api.get_trade()`                                            | 本地风控规则接口                     |
| 保证金试算      | `TqScenario(api, account=..., positions=..., init_balance=...)`                                                            | —                                    |

接口口径：

- `get_kline_serial` 单次 `data_length` ≤ 10000；日线 `duration` 必须是 86400 的整数倍。
- `get_*` 返回持续更新的引用：只订阅一次并保存对象，用 `wait_update()` 推进，用 `is_changing()` 判断更新；禁止在循环中重复订阅，禁止用 `sleep()` 等数据。
- `quote.datetime` 是字符串；K 线 `datetime` 是纳秒时间戳，转换时显式指定 `unit="ns"` 并按北京时间解释。
- 日线 K 线的 `datetime` 为交易日当天 00:00，同一根日线已包含前一自然日 21:00 起的夜盘；日线的交易日直接取 `datetime` 的日期。
- 无成交的 K 线可能返回 `close=NaN`、`volume=0` 的整行；序列开头不足 `data_length` 时有 `datetime=0` 的填充行。
- 主连 `KQ.m@...` 只能看不能下单；交易、保证金与手续费计算一律使用 `quote.underlying_symbol` 解析出的具体合约，`underlying_symbol` 为空时视为数据未就绪。
- 主连 `KQ.m@...` 的 `margin`、`commission` 为空，`expire_datetime` 为 nan，`open_min_*_order_volume` 为 0；保证金、手续费、最小开仓手数与到期日一律取具体合约的 `quote` 或 `query_symbol_info`。
- CZCE 合约代码只含三位年月（如 `RM601`），同一代码在 10 年后重复，`get_kline_serial` 返回的序列会混入 10 年前同名合约的 K 线；具体合约 K 线必须按 `(expire_datetime − 900 天, expire_datetime]` 截取。
- 交易时段只依据 `quote.trading_time` 与交易日历，不依赖 `get_trading_status`。
- 历史合约发现不得用 `expired=False` 过滤；历史合约是否可用以能否取到 K 线为准。
- 天勤服务器每日 19:00–19:30 为运维时间，此时段不安排连接、计划重启与数据同步。

### 3.2 合约与周期

| 序列      | 合约代码                         | 周期        | 用途                                             |
| --------- | -------------------------------- | ----------- | ------------------------------------------------ |
| 主连      | `KQ.m@{EX}.{product}`            | 3600、86400 | 换月表来源、实时主连价格、复权校验；不作价格来源 |
| 具体合约  | `{EX}.{product}{yymm}`           | 3600、86400 | 信号序列拼接、复权价差、交易标的                 |
| 次主力    | 到期晚于主力的合约中持仓量最大者 | 86400       | 期限结构过滤 F、策略 I、§4.5 第 13 条换月窗口 |
| 指数      | `KQ.i@{EX}.{product}`            | 86400       | 复权序列校验                                     |
| H4 时段线 | 本地由 1H 合成                   | —           | 中周期结构确认                                   |

8000 根 1H 实测覆盖约 4.7 年（有夜盘品种每日 7 根，起点 09/10/11/13/14/21/22 点），8000 根日线覆盖约 10 年上市历史。

### 3.3 存储布局

```text
data/
├── raw/<YYYYMMDD>/             # 原始快照：只写一次，之后只读；本地库由它构建
├── kline/
│   ├── 1h/KQ.m@CZCE.FG.csv
│   ├── 1h/CZCE.FG509.csv
│   ├── 1d/KQ.m@CZCE.FG.csv
│   └── 1d/CZCE.FG509.csv
├── adjusted/
│   └── 1h/FG.csv              # 前复权主连缓存（锚点 = 最新交易日），含 contract、adj 列；仅供实盘预热与查看
├── rolls/FG.csv               # trading_day, contract（信号序列换月表，KQ.m 口径）
├── contracts.json             # 每个具体合约：price_tick、volume_multiple、expire_datetime、trading_time；
│                              # 快照日的 upper_limit、lower_limit、pre_settlement、margin、commission
├── calendar.csv               # 交易日历
└── meta/sync_state.json       # 每个文件的最后 K 线、行数、校验结果、缺口
```

研究与回测不读取 `adjusted/` 缓存，一律调用 `RollMap.adjusted(product, period, end=E)` 由 `kline/` 原始数据按 §3.5 第 8 条重算。日线与 H4 不单独存储复权文件（§3.6）。

K 线文件结构（UTF-8 CSV，按 `datetime` 升序，主键 `datetime`）：

| 列                          | 类型           | 说明                            |
| --------------------------- | -------------- | ------------------------------- |
| `datetime`                  | int64          | K 线起点，北京时间纳秒          |
| `trading_day`               | int (YYYYMMDD) | 交易日归属                      |
| `open` `high` `low` `close` | float          | 价格                            |
| `volume`                    | int            | 成交量                          |
| `open_oi` `close_oi`        | int            | 起止持仓量                      |
| `contract`                  | str            | 仅复权文件，该 K 线所属具体合约 |
| `adj`                       | float          | 仅复权文件，累计复权价差        |

写入方式：写临时文件 `*.tmp` 后 `os.replace` 原子替换，任何时刻磁盘上只存在完整文件。数据量很小（单文件年增约 1,500 行），不引入 Parquet 依赖。

### 3.4 增量更新机制

```text
sync(symbol, duration):
  1. local = store.load(symbol, duration)                     # 可能为空
  2. remote = api.get_kline_serial(symbol, duration, 8000)    # 等待数据就绪
  3. remote = remote[remote.datetime > 0]                   # 去掉启动填充行
     remote = remote.iloc[:-1]                              # iloc[-1] 是正在形成的 K 线
     close 为 NaN 的无成交行剔除，行数记入 meta
  4. 若 local 非空:
       overlap = local ∩ remote（按 datetime）
       若 overlap 为空 且 local.last < remote.first:
           记录缺口 [local.last, remote.first]，标记 gap=true，告警 WARN
       若 overlap 中 OHLCV 不一致的行数 > 0:
           以 remote 为准覆盖，记录差异行数；差异 > 3 行告警 WARN
  5. merged = concat(local, remote).drop_duplicates("datetime", keep="last").sort()
  6. 质量校验（§3.7），失败则不写入并告警
  7. 补充 trading_day 列，原子写入，更新 meta
```

- 实盘进程启动时对全部订阅序列执行一次 `sync`，之后每根 1H/1D 收盘时只追加该根 K 线。
- 实时订阅直接使用 `data_length=8000`。全市场候选约 40~60 个品种，按 `04-live-ops.md` §6.6 的订阅范围约 150 个序列，内存约 150 MB，可同时满足指标预热与增量落盘。
- 离线超过 8000 根造成的缺口无法用免费接口补齐，`meta` 中永久记录缺口区间，回测引擎跳过缺口所在交易日的信号。
- 每日 15:15 与夜盘收盘后 15 分钟执行一次全量 `sync`，修正盘中追加可能产生的偏差。该 `sync` 使用实盘进程中已订阅的序列，不新建会话。
- 具体合约（含已下市合约）的历史回填由 `scripts/sync_data.py` 在独立的短会话中串行执行，完成后关闭 TqApi。实测两个 TqApi 会话可同时在线（会话 A 取数期间建立会话 B 成功，A 仍能完成新请求）；取数仍按串行礼仪执行，回填优先在实盘进程停止或非交易时段运行。

### 3.5 换月表与前复权序列

主连 K 线在换月处存在价差跳空，直接计算通道与均线会产生假突破，信号计算一律使用本地复权序列。

1. 换月表：`query_his_cont_quotes(KQ.m@..., n)` 获取历史每日主力合约，与本地 `rolls/*.csv` 合并；之后每日收盘追加当日 `quote.underlying_symbol`。换月表按交易日记录：主力在交易日 d 由 X 变为 Y 时，d 的夜盘 K 线起即属于 Y。`n` 的可用上限实测为 2000（更早返回被截断），主连换月表最早可回溯到 2018-08-31；更早区间记为缺口。
2. 复权方式：加法前复权。信号序列的价格一律取**具体合约 1H**（第 4、10 条），最新一段保持真实价格，历史段整体平移。
3. 换月日 d（主力由 X 切换为 Y）的价差：`gap = close_Y − close_X`，两者取 d 的前一交易日及之前、X 与 Y **都有成交的最近同一根** 1H（起点相同）的收盘价；在 d 之前 5 个交易日内找不到这样的 K 线时，退回各自最后一根有成交 1H 的收盘价，并把该换月记入数据报告 `roll_gap_fallback`。d 之前全部 K 线的 OHLC 加上累计 `gap`，`adj` 列记录该行的累计平移量。
4. 信号序列 = 换月表归属的具体合约 1H 行按交易日拼接（每根 K 线的 `contract` 列为该交易日的主力合约），再按第 2、3 条平移。具体合约 K 线从各自合约的 1H 序列取得；单个合约上市期内 1H 不超过 8000 根，可完整获取。
5. 实盘指标输入 = 复权历史（截至最近一次换月）+ 换月后的具体合约实时 1H（`quote.underlying_symbol` 的序列，真实价格，无需平移）。
6. 校验：复权信号序列的日收益率与 `KQ.i@` 指数日收益率相关系数 < 0.95 时告警。日收益率用真实价格计算（同一合约内的价格变化，换月日用新合约当日收盘相对新合约前一日收盘）。
7. 价格域划分（强制）：
   - 信号域：指标、通道、均线、Regime、ATR、`vol_ratio` 只用复权序列。
   - 金额域：成交价、止损触发与成交、保证金、按成交额计费的手续费、涨跌停距离、盈亏，一律用所交易具体合约的真实价格。回测中真实价格取该合约自身的 1H 序列 `kline/1h/<合约>.csv`，并逐行校验 `复权价 − adj == 真实价`，误差 > 0.5 跳视为数据错误，拒绝运行。
   - 比率类指标的分母一律用真实价格，例如 `BBW = (BOLL_up − BOLL_dn) / (BOLL_mid − adj[t])`。
   - 信号价转换为下单价：`真实价 = 复权价 − adj[t]`，信号 K 线属于当前段时 `adj = 0`。
8. 复权锚点：`RollMap.adjusted(product, period, end=E)` 每次调用都由原始数据重算，只使用 `trading_day ≤ E` 的换月记录，E 之前最新一段保持真实价格；禁止先读全量复权文件再截取。回测 `E = 本次运行的 data_end`（研究各折为该折的数据读取上限，留出集为 `holdout.end`）；实盘 `E = 当前交易日`。加法复权下差值类指标与 E 无关，统一口径是为了保证数据读取不越过 `data_end`。
9. §3.7 的"价格 > 0"与"异常跳变"只作用于原始序列（具体合约、主连），不作用于复权序列（复权历史价格允许 ≤ 0）。
10. 价格来源与无成交行：信号序列只使用具体合约 1H 的价格，`KQ.m` 仅提供换月表与校验基准。实测同一时刻的 `KQ.m` 与具体合约 K 线可能存在 1–2 跳差异（两者生成方式不同），且 `KQ.m` 的无成交行会带陈旧收盘价，因此 `KQ.m` 不得作为价格来源；`volume == 0` 的具体合约行不进信号序列（剔除行数写入数据报告）。换月表取自 `query_his_cont_quotes`，个别换月日比 `KQ.m` 的实际拼接晚一个交易日，该差异写入数据报告的 `roll_alignment_mismatch`，不改变拼接规则。

### 3.6 交易日归属与 H4 时段线

- 交易日归属：设 K 线起点的北京时间为 t。t 在 18:00 之后时基准日为 t 的日历日；t 在 03:00 之前时基准日为前一个日历日；交易日 = 交易日历中严格晚于基准日的第一个交易日。日盘 K 线（09:00–15:00）的交易日为当日。因此周五夜盘与周六凌晨 K 线都归属下周一。
- 量能槽位：1H K 线的起点与时长以实测为准，含休市的 K 线（如上午小节休息、午休前后）实际交易时间不足 1 小时。所有量能比较统一使用槽位归一量能，禁止直接与 `SMA(volume, 20)` 比较：
  `vol_ratio[t] = volume[t] / mean{ volume[s] | s 的起点时分 = t 的起点时分，s.trading_day 属于 t.trading_day 之前（不含当日）最近 20 个交易日，且该槽位有成交 }`；样本少于 10 个时为 NaN，NaN 视为量能过滤不通过。
- H4 时段线：国内期货交易时段不连续，按自然 4 小时切分会产生残缺 K 线，因此按交易时段合成，每个交易日最多 3 根：
  - 夜盘段：21:00 至夜盘收盘
  - 上午段：09:00 至 11:30
  - 下午段：13:30 至 15:00
- 回测中 H4 分组由数据驱动：按 K 线起点时刻落入 21:00–03:00、09:00–11:30、13:30–15:00 三个时间窗分组，不依赖当前的 `trading_time`（历史上夜盘时段有过调整与暂停，例如 2020 年部分时期夜盘暂停）。夜盘暂停期间的交易日只有日盘两段 H4，`vol_ratio` 的同槽位样本自然减少，样本 < 10 时为 NaN，按规则视为量能过滤不通过；交易日归属与"时段首根"判定同样按数据驱动，测试必须覆盖"夜盘暂停期"与"夜盘收盘时间变更"两种历史情形。
- 信号用的 H4 与 1D 在所有模式中一律由复权 1H 按交易日合成：`open` = 首根 open，`high`/`low` = 极值，`close` = 末根 close，`volume` = 求和，`close_oi` = 末根 close_oi，`contract` = 末根 contract。订阅的 1D 只用于数据校验、期限结构与入池流动性统计。不单独存储 H4 与复权 1D 文件。
- H4 只在该时段最后一根 1H 结算后生成；交易日 d 的 1D 只在 d 最后一根 1H 结算后生成。Regime(d) 与全部日线指标作用于 d 之后第一个交易日（含其夜盘）的全部 K 线；d 日内任何时刻不得使用 d 的未完成日线。

### 3.7 数据质量校验

| 检查项   | 规则                                                                                        | 处理                         |
| -------- | ------------------------------------------------------------------------------------------- | ---------------------------- |
| 价格合法 | `low ≤ open, close ≤ high`；原始序列价格 > 0（复权序列不检查正值）                          | 拒绝写入                     |
| 时间单调 | `datetime` 严格递增                                                                         | 去重排序后复检               |
| 时段合法 | K 线起点落在合约交易时段内                                                                  | 剔除并记录                   |
| 异常跳变 | 原始序列单根相对前收的涨跌幅 > max(`limit_pct` × 1.2, 截至前一交易日近 `jump_window_days` 个交易日单根涨跌幅的 `jump_quantile` 分位)（`limit_pct` 为 nan 时只用分位项）         | 标记可疑，当日禁止该品种开仓 |
| 复权一致 | 复权价 − adj 与对应具体合约真实价相差 > 0.5 跳                                              | 拒绝用于回测，告警           |
| 合约区间 | 具体合约 K 线必须落在 `(expire_datetime − 900 天, expire_datetime]` 内（CZCE 代码十年歧义） | 剔除区间外的行并记录         |
| 零成交   | 连续 3 根 `volume == 0`（交易时段内）                                                       | 标记流动性异常               |
| 数据陈旧 | 交易时段内 `quote.datetime`（字符串，解析后比较）超过 60 秒未变化                           | 触发熔断 `DATA_STALE`        |

### 3.8 K 线收盘判定（BarClock）

K 线序列的 `iloc[-1]` 是正在形成的 K 线；TqSdk 要等下一笔成交落入新周期才生成新 K 线，冷门品种与时段末尾 K 线因此会延迟数秒到数小时才"出现收盘"。收盘判定以时间为准、新 K 线为辅：

1. 定时结算：BarClock 按 `quote.trading_time` 计算每个槽位的理论结束时间 `T_end`（含休市的 K 线取其最后一段交易的结束时刻）。在 `T_end + 3 秒`，对所有在该时刻结束的品种统一结算：在序列末尾两根（`iloc[-1]`、`iloc[-2]`）中找起点等于该槽位起点的 K 线，视为已收盘并取用；找不到（本槽位无成交、未生成 K 线）时，该品种本批不产生新信号，记录"无成交"，不得用更早的 K 线重复计算。
2. 新 K 线出现：`api.is_changing(klines.iloc[-1], "datetime")` 为真且 `iloc[-2]` 尚未结算时，立即按第 1 条的规则结算该 K 线（用于定时结算之前已出现新 K 线的情况）。
3. 迟到行情：结算后才到达、属于已结算 K 线的成交不改变本批信号，只记录修订量；日终全量 `sync` 以最终数据落盘。

同一根 K 线只确认一次，以 `datetime` 去重；确认前检查 `datetime > 0` 且 OHLC 无 NaN。交易时段判断只依据 `quote.trading_time` 与交易日历，不使用 `get_trading_status`。

收盘时刻在休市后产生的信号进入待执行队列，在下一交易时段开盘 60 秒后执行，并做跳空校验（见 `04-live-ops.md` §6.1）。

### 3.9 数据层接口

```python
class KlineStore:
    def load(self, symbol: str, period: str) -> pd.DataFrame: ...
    def save_atomic(self, symbol: str, period: str, df: pd.DataFrame) -> None: ...
    def append(self, symbol: str, period: str, bar: Bar) -> None: ...

class DataSync:
    def sync(self, symbol: str, period: str) -> SyncReport: ...
    def sync_all(self, products: list[str]) -> list[SyncReport]: ...

class RollMap:
    def main_contract(self, product: str, trading_day: int) -> str: ...
    def spliced(self, product: str, period: str, end: int) -> pd.DataFrame: ...        # 具体合约拼接的真实价格序列
    def adjusted(self, product: str, period: str, end: int) -> pd.DataFrame: ...   # §3.5 第 8 条，end = E
    def on_daily_close(self, product: str, underlying: str, trading_day: int) -> RollEvent | None: ...

def roll_plan(product: str, trading_day: int, held_contract: str, main_contract: str,
              daily_oi: Callable[[str, int], int | None], forced_day: int, cfg: RollConfig) -> RollPlan | None:
    """04-live-ops.md §6.2 持仓换月判定。回测与实盘共用；daily_oi(contract, day) 返回该合约该交易日日线 close_oi。"""

class BarClock:
    def closed_bars(self, now: datetime) -> list[Bar]: ...
    def is_trading(self, product: str, now: datetime) -> bool: ...
    def session_end(self, product: str, now: datetime) -> datetime: ...
```

### 3.10 全市场品种发现与数据可用性

交易池不设固定品种名单（`02-risk.md` §4.1），候选品种由 `scripts/discover_products.py` 按规则生成：

1. 对 `universe.toml [pool].permitted_exchanges` 中每个交易所调用 `api.query_quotes(ins_class="CONT", exchange_id=ex)` 得到主连列表，解析出品种代码；排除 `[pool].excluded_products`、期权、组合合约与非商品期货。
2. 对每个品种取当前主力 `quote`：`volume_multiple`、`price_tick`、`trading_time`、`margin`、`commission`、`upper_limit`、`lower_limit`、`pre_settlement`、`open_min_limit_order_volume`、`open_min_market_order_volume`。
3. 由任务 1 读取 `discover_products.py` 的输出文件，生成 `universe.toml` 的 `[products.*]`：`exchange`、`sector`、`cluster` 按 `02-risk.md` §4.1 的板块与初始相关性簇表填写（表中没有的品种：`sector` 按该表的板块归类规则，`cluster` = 品种代码自身）；`limit_pct = round(upper_limit / pre_settlement − 1, 3)`。
4. 原始快照（`scripts/snapshot_raw.py`）覆盖生成出的全部品种：主连 1H/1D、指数 1D、换月表、换月表中出现过的每个具体合约 1H/1D，以及每个交易日的次主力合约日线（次主力不一定出现在换月表中，按"品种 + 年月"规则生成候选代码逐个取 K 线确认，不依赖 `query_quotes` 的已下市列表）。
5. 数据可用性：每个品种的数据可用起点 = 其复权 1H 序列的首个交易日，由数据层在运行时计算并写入数据报告；品种的可交易起点由预热规则决定（`05-backtest-rollout.md` §7.1"预热与样本边界"），不写入配置。
6. 研究窗口固定为 `[research_start, research_end]`，`research_start` = 基准品种（`[pool].benchmark`）复权 1H 起点的中位数所在交易日；任何单个品种起点较晚都不缩短研究窗口，该品种在可交易起点之前不参与（P11，`05-backtest-rollout.md` §7.10）。
7. 数据报告写明每个品种的实际起止、行数、缺口、`roll_gap_fallback` 次数，以及按 §7.4 第 2 条切分出的 Walk-Forward 折数与各折区间。