# 商品期货 CTA 系统 · 总览与架构

## 1. 系统概述与核心指标

### 1.1 系统定位

基于 TqSdk 免费版的轻量化商品期货中低频趋势交易系统。面向 3 万元级小资金账户，以 1 小时 K 线为主信号周期、日线定方向，多策略组合运行，单品种固定 1 手，24 小时无人值守覆盖日盘与夜盘。研究、回测、影子盘、实盘四种模式共用同一套策略、组合与风控代码，只替换数据源与撮合端。

### 1.2 资金与收益目标

| 指标                 | 数值                             | 口径                             |
| -------------------- | -------------------------------- | -------------------------------- |
| 初始本金             | 30,000 元                        | 实盘入金                         |
| 定投                 | 每月 1,000 元                    | 净值单位法记账，不计入收益       |
| 目标年化收益         | ≥ 30%（月均复利约 2.21%）        | 按净值（NAV）计算                |
| 组合最大回撤         | 目标 ≤ 20%，研究阶段容忍上限 25% | 按净值峰值回撤计算               |
| 内部强平线           | 18%                              | 预留空间给跳空与滑点             |
| 单笔最大亏损         | ≤ min(600 元, 2% × 权益)         | 含滑点与手续费                   |
| 单笔风险目标区间     | 300 ~ 550 元                     | 入池可行性按 550 元测算          |
| 组合风险敞口（Heat） | ≤ 8% × 权益                      | 未保本持仓到止损价的风险之和     |
| 单手保证金红线       | ≤ 5,000 元                       | 开仓前预估 + 成交后核对          |
| 总保证金占用         | 目标 ≤ 45%，硬上限 50%           | 相对动态权益                     |
| 同时持仓品种         | 3 ~ 4 个                         | 按资金档位确定                   |
| 平均持仓周期         | 3 ~ 8 个交易日（中位约 4 日）    | 时间止损上限见 `02-risk.md` §4.6 |
| 年交易笔数           | 50 ~ 90 笔（开平为一笔）         | 组合合计                         |
| 趋势类策略盈亏比     | ≥ 2.0                            | 平均盈利 / 平均亏损              |
| 交易成本占毛利       | ≤ 25%                            | 手续费 + 滑点                    |

### 1.3 收益可行性测算

| 参数                     | 假设                                                  |
| ------------------------ | ----------------------------------------------------- |
| 平均单笔风险 1R          | 450 元                                                |
| 胜率                     | 38%                                                   |
| 平均盈利 / 平均亏损      | 2.7R / 0.85R（部分亏损单在保本位离场）                |
| 单笔期望                 | 0.38 × 2.7 − 0.62 × 0.85 ≈ 0.50R ≈ 225 元（未扣成本） |
| 扣除成本后期望           | 约 0.35R ≈ 160 元                                     |
| 达成 9,000 元/年所需笔数 | 约 56 笔                                              |

20% 回撤约等于 13R。按 38% 胜率、每年约 60 笔估算，一年内出现连续 8 笔亏损的概率接近一半，因此账户级风控在回撤 12%（约 8R）停止新开仓，在 18% 强平，见 `02-risk.md` §4.7。

### 1.4 硬性约束

1. 仅使用 TqSdk 免费版接口；禁止使用 `get_kline_data_series`、`get_tick_data_series`、`DataDownloader`、本地风控规则、`get_trading_status` 等需付费权限的功能。
2. 信号周期为 1H、H4（时段线）、1D；禁止 Tick 级与分钟级信号；实时行情仅用于止损触发与下单定价。
3. 单一品种（跨所有策略）最多持有 1 手；禁止加仓、禁止亏损加仓、禁止马丁格尔、禁止锁仓。
4. 全局同时持仓 3 ~ 4 个品种；总保证金不超过权益的 50%。
5. 每笔开仓必须同时生成止损价；止损价只能向有利方向移动。
6. 开仓当日除止损类退出外不主动平仓，规避平今手续费。
7. 所有参数集中在配置文件，策略代码中不出现魔法数字。
8. TqSdk 版本固定为 3.10.6（与仓库内 `tqsdk/` 源码一致），不升级；Python ≥ 3.9（推荐 3.11）。程序一律在 `future/` 目录下运行，避免仓库根目录的 `tqsdk/` 源码遮蔽已安装的包。
9. 接口签名、字段含义与调用时序以已安装的 TqSdk 源码为准，其次以 `future/skills/tqsdk-trading-and-data/` 技能包为准。

### 1.5 非目标

- 高频、Tick 抢单、日内回转交易、做市。
- 期权、股票、跨品种或跨期套利交易（期限结构只作为方向过滤器）。
- 机器学习调参、逐品种单独优化参数。
- 单品种多手仓位管理与金字塔加仓。
- Web 管理界面与对外开放端口。
- 人工主观干预下单（仅保留暂停、恢复、一键清仓三个控制命令）。

### 1.6 设计原则

- **单进程单 TqApi**：TqApi 非线程安全，行情、信号、下单全部在主线程事件循环中完成；仅告警发送使用独立线程。
- **同码多用**：回测与实盘调用同一组 `Strategy`、`Portfolio`、`RiskEngine`、`StopManager`。
- **收盘决策、实时止损**：开平仓信号只在 K 线收盘时计算；止损触发基于实时价格判断。
- **只跑冻结配置**：`paper`、`shadow`、`live` 必须以 `--frozen frozen/<候选编号>` 启动，缺少该参数或校验失败即拒绝启动。冻结目录的 `SHA256SUMS` 覆盖下列文件（以 `future/` 为根，清单由代码常量 `cta.config.FROZEN_FILES` 唯一维护）：
  `config/settings.toml`、`config/universe.toml`、`config/strategies.toml`、`config/costs.toml`（以上为副本）、`CANDIDATE.json`（`{"id", "conditional"}`）、`cta/config.py`、`cta/models.py`、`cta/clock.py`、`cta/indicators.py`、`cta/regime.py`、`cta/universe.py`、`cta/risk.py`、`cta/stops.py`、`cta/guard.py`、`cta/portfolio.py`、`cta/strategies/*.py`、`cta/data/roll.py`、`cta/data/bars.py`、`cta/data/term.py`。执行、持久化、告警等工程代码不在冻结范围内。
- **运行时配置叠加**：运行时配置 = `frozen/<编号>/*.toml`，再按文件名升序叠加 `config/overlay_*.toml`。overlay 不在 `SHA256SUMS` 内，加载时逐键校验只能收紧（数值上限只能变小、下限只能变大、`allow_open` 只能由 true 变 false、尺度只能向保守移动），否则拒绝启动。允许的键仅有：`[position].max_products_cap`、`[strategies.<X>].allow_open`、`[strategies.<X>].max_scale`、`[universe].disable_products`。
- **决策成本与实际成本分离**：冻结的 `costs.toml` 只用于决策（`risk_money`、保本价、回测）；实际费率写入 `config/costs_actual.toml`，只用于报告与滑点归因（`05-backtest-rollout.md` §7.9）。
- **失败即保守**：数据异常、断线、状态不一致时禁止新开仓，只允许减仓。
- **零重型依赖**：运行依赖仅 `tqsdk` 及其自带依赖（pandas、numpy、requests），其余使用标准库（`tomllib`、`sqlite3`、`json`、`logging`、`threading`）。

## 2. 轻量化系统整体架构与目录结构设计

### 2.1 运行模式

| 模式       | 用途                             | 账户对象                                     | 数据源       | 撮合                        |
| ---------- | -------------------------------- | -------------------------------------------- | ------------ | --------------------------- |
| `research` | 指标与信号研究                   | 无                                           | 本地 CSV     | 无                          |
| `backtest` | 历史回测、Walk-Forward、蒙特卡洛 | 无                                           | 本地 CSV     | `SimBroker`（本地 1H 撮合） |
| `verify`   | 回测结果交叉验证                 | `TqSim` + `TqBacktest`（需账户具备回测权限） | 天勤回测行情 | TqSdk 回测撮合              |
| `paper`    | 本地模拟，验证工程链路           | `TqSim(init_balance=30000)`                  | 实时行情     | TqSim                       |
| `shadow`   | 影子盘，验证真实环境与滑点       | `TqKq()` 快期模拟                            | 实时行情     | 快期模拟服务器              |
| `live`     | 实盘                             | `TqAccount(broker_id, account_id, password)` | 实时行情     | 期货公司柜台                |

`live` 模式内部同时维护一本理论账本（按信号价成交），用于逐笔归因实盘滑点。

### 2.2 整体架构

```mermaid
flowchart LR
    subgraph Data[数据层]
        TQ[TqApi 行情与交易]
        SYNC[DataSync 增量拼接]
        STORE[(本地 K 线库 CSV)]
        ROLL[RollMap 换月表与复权]
    end
    subgraph Core[决策层]
        CLOCK[BarClock 收盘判定]
        REG[Regime 日线方向]
        UNI[Universe 动态交易池]
        STRAT[策略引擎 A/B/C/D/E]
        TERM[期限结构过滤 F]
        PF[Portfolio 信号仲裁与互斥]
    end
    subgraph Risk[风控层]
        RK[RiskEngine 开仓前校验]
        ACC[AccountGuard 账户风控状态机]
        STOP[StopManager 止损/保本/吊灯]
        FUSE[CircuitBreaker 异常熔断]
    end
    subgraph Exec[执行与运维]
        EX[Executor 下单/追单/撤单/换月]
        STATE[(state.json + journal.sqlite)]
        ALERT[Alerter Webhook]
    end

    TQ --> SYNC --> STORE --> ROLL --> REG
    TQ --> CLOCK --> STRAT
    ROLL --> STRAT
    REG --> STRAT
    UNI --> PF
    STRAT --> TERM --> PF --> RK --> EX --> TQ
    ACC --> RK
    FUSE --> RK
    TQ --> STOP --> EX
    EX --> STATE
    ACC --> ALERT
    FUSE --> ALERT
    EX --> ALERT
```

### 2.3 主循环

```python
def run(app):
    app.boot()                      # 加载配置、状态、本地数据；连接 TqApi；对账
    while not app.should_exit():
        app.api.wait_update(deadline=time.time() + 1)
        now = app.clock.now()

        app.fuse.on_tick(now)                       # 心跳、断线、数据陈旧检测
        app.account_guard.on_tick(now)              # 权益、回撤、保证金率
        for product in app.watched_products:
            if app.api.is_changing(app.quotes[product], "last_price"):
                app.stops.on_price(product)         # 实时止损触发
        for bar in app.clock.closed_bars(now):      # 定时结算（T_end + 3 秒）确认收盘的 1H/H4/1D K 线
            app.data.append_closed_bar(bar)
            app.stops.on_bar_close(bar)             # 保本、吊灯、时间止损更新
            app.signal_buffer.extend(app.strategies.on_bar(bar))
        if app.signal_buffer.ready(now):            # 本结算时刻的全部品种已结算，批量仲裁
            orders = app.portfolio.arbitrate(app.signal_buffer.drain())
            for intent in orders:
                if app.risk.check(intent).ok:
                    app.executor.submit(intent)
        app.executor.step(now)                      # 超时撤单、追价、换月腿推进
        app.scheduler.step(now)                     # 日终任务、计划重启、日报
        app.control.poll()                          # 暂停/恢复/清仓命令
        app.state.flush_if_dirty()
        app.health.beat(now)                        # 写心跳文件
    app.shutdown()                                  # 持久化状态后退出，持仓与止损由重启后接管
```

### 2.4 目录结构

项目目录 `future/` 与 `tqsdk/` 同级，可独立打包部署。

```text
future/
├── design/
│   ├── README.md              # 设计文档索引
│   ├── 00-overview.md         # 目标、约束、架构、目录、核心数据结构
│   ├── 01-data.md             # 数据层
│   ├── 02-risk.md             # 交易池与风控
│   ├── 03-strategy.md         # 多策略引擎
│   ├── 04-live-ops.md         # 实盘工程化与部署
│   └── 05-backtest-rollout.md # 回测验证与上线
├── config/
│   ├── settings.toml          # 运行模式、账户环境变量名、风控阈值、执行、换月、调度
│   ├── universe.toml          # 候选品种、板块、相关性簇、涨跌停幅度、入池阈值
│   ├── strategies.toml        # 策略启用、尺度、适配品种、槽位、优先级、三档参数
│   ├── costs.toml             # 决策用手续费、滑点、保证金率（冻结）
│   ├── costs_actual.toml      # 实际费率，仅用于报告与归因（不冻结）
│   └── overlay_*.toml         # 可选，只能收紧（§1.6）
├── cta/
│   ├── __init__.py
│   ├── app.py                 # 入口：python -m cta.app --mode <mode> --frozen frozen/<编号> [--dry-run]
│   ├── config.py              # TOML 加载与校验，生成不可变配置对象
│   ├── models.py              # 全局数据结构（dataclass）
│   ├── clock.py               # 交易时段、交易日归属、K 线收盘判定
│   ├── indicators.py          # EMA/SMA/ATR/Donchian/Keltner/Bollinger/ADX/RSI
│   ├── regime.py              # 日线方向判定
│   ├── data/
│   │   ├── store.py           # CSV 读写、原子写入、元数据
│   │   ├── sync.py            # 8000 根拉取与增量拼接
│   │   ├── roll.py            # 换月表、前复权序列
│   │   ├── bars.py            # H4 时段线合成、数据质量校验
│   │   └── term.py            # 主力/次主力期限结构
│   ├── universe.py            # 动态交易池
│   ├── strategies/
│   │   ├── base.py            # Strategy 接口、信号状态机基类
│   │   ├── a_breakout.py
│   │   ├── b_pullback.py
│   │   ├── c_squeeze.py
│   │   ├── d_meanrev.py
│   │   └── e_xsmom.py         # 延后：满足启用条件前不实现
│   ├── portfolio.py           # 信号仲裁、槽位、品种锁与板块限额
│   ├── risk.py                # RiskEngine 开仓前校验管线
│   ├── guard.py               # AccountGuard 账户风控状态机、净值单位
│   ├── stops.py               # StopManager 持仓止损状态机
│   ├── fuse.py                # CircuitBreaker 异常熔断
│   ├── execution.py           # Executor 订单状态机、追价、换月
│   ├── broker/
│   │   ├── base.py            # Broker 抽象
│   │   ├── tq.py              # TqSim / TqKq / TqAccount 适配
│   │   └── sim.py             # 回测撮合
│   ├── state.py               # state.json 快照、journal.sqlite 流水、对账
│   ├── alert.py               # Webhook 告警队列与发送线程
│   ├── control.py             # 控制文件命令
│   └── report.py              # 日报、周报
├── backtest/
│   ├── engine.py              # 事件驱动 1H 回测
│   ├── costs.py               # 成本与惩罚模型
│   ├── metrics.py             # 绩效指标
│   ├── walkforward.py         # 滚动样本外
│   ├── montecarlo.py          # 交易序列自助重抽样
│   ├── verify_tq.py           # TqBacktest 交叉验证
│   └── run.py                 # 命令行入口
├── scripts/
│   ├── probe_tqsdk.py         # 免费版接口边界实测（只读）
│   ├── snapshot_raw.py        # 原始数据快照（只追加，不修改）
│   ├── sync_data.py           # 由原始快照构建本地库；短会话增量同步
│   ├── export_journal.py      # 运行中导出 journal 一致性快照
│   ├── check_rules.py         # 禁用接口、口径违例与硬编码凭据扫描
│   ├── verify_progress.py     # 研发进度自检（cta/ 不得引用）
│   ├── guard_run.py           # 带超时运行外部命令，超时只结束自己启动的进程树
│   ├── job.py                 # 后台作业启动与状态查询
│   ├── net_preflight.py       # 联网前 30 秒连通性预检
│   ├── supervise.py           # 本机（无 Docker）进程守护：退出后自动拉起
│   ├── healthcheck.py         # Docker 健康检查
│   └── ctl.py                 # 写入控制命令：pause/resume/flatten/status
├── tests/                     # 含 fixtures/（测试替身与合成数据）
├── runs/                      # 回测与研究运行产物：runs/<轮次>/<尺度>-<kind>-<时间戳>/
├── frozen/                    # 冻结候选：配置副本 + SHA256SUMS（覆盖 §1.6 清单）
├── data/                      # 运行时生成，不入库
├── state/                     # 运行时生成，不入库
├── logs/                      # 运行时生成，不入库
├── conftest.py                # 把 future/ 加入 sys.path
├── pytest.ini                 # timeout = 120（pytest-timeout）
├── Dockerfile
├── docker-compose.yml
├── requirements.txt           # tqsdk==3.10.6
├── requirements-dev.txt       # -r requirements.txt、pytest、pytest-timeout
└── .env.example
```

### 2.5 配置结构

配置键名以本节为准，代码不得自行增删键名；`cta/config.py` 对未知键、缺失键、类型错误一律报错。未填写的数值用 TOML 的 `nan` 表示，加载时按 §2.5 末尾"缺失值规则"处理。带 `# Cn` 注释的键受规则页不可变约束保护，校验越界即拒绝加载。

`config/settings.toml`

```toml
[runtime]
mode = "shadow"                            # research | backtest | verify | paper | shadow | live
timezone = "Asia/Shanghai"
restart_times = ["03:00", "16:30"]         # paper 模式不执行（04-live-ops.md §6.6）
maintenance_window = ["19:00", "19:30"]    # 天勤运维时间：不连接、不重启、不同步

[account]
tq_user_env = "TQ_AUTH_USER"
tq_pass_env = "TQ_AUTH_PASSWORD"
broker_id_env = "TQ_BROKER_ID"
account_id_env = "TQ_ACCOUNT_ID"
account_pass_env = "TQ_ACCOUNT_PASSWORD"

[position]
lots_per_product = 1                       # C2：只能为 1
max_products_tiers = [[0, 3], [36000, 4]]  # [动态权益下限, 最大持仓品种数]，C3：任一值 ≤ 4
caution_max_products = 2
conditional_max_products = 2               # candidate.conditional = true 时的全局上限（05 §7.5）

[risk]
per_trade_cap = 600                        # C4：≤ 600
per_trade_pct = 0.02                       # C4：≤ 0.02
caution_r_max = 400
pool_feasible_risk = 550
heat_pct = 0.08                            # ≤ 0.08
caution_heat_pct = 0.05
margin_target_pct = 0.45                   # C3：≤ 0.45
margin_hard_pct = 0.50                     # C3：≤ 0.50
per_lot_margin_cap = 5000                  # C4：≤ 5000
available_min_pct = 0.50
daily_loss_pct = 0.03
min_stop_ticks = 5
min_stop_atr = 1.0
max_spread_ticks = 2
quote_fresh_seconds = 10
limit_distance_atr = 2.0
open_delay_seconds = 60
roll_block_oi_ratio = 0.8
holiday_min_closed_days = 3
risk_ratio_halt = 0.60
risk_ratio_reduce = 0.80

[guard]
caution_dd = 0.07                          # C6：不得高于
halt_dd = 0.12                             # C6：不得高于
flatten_dd = 0.18                          # C6：不得高于
recover_dd = 0.04
halt_cooldown_days = 5
halt_rearm_extra_dd = 0.05
strategy_loss_demote = 4
strategy_loss_pause = 6
strategy_resume_shadow_r = 2.0

[stops]
atr_period = 20
initial_atr_mult = 2.0                     # C5：≤ 2.0
min_initial_atr_mult = 1.0
breakeven_r = 1.5                          # C5：固定 1.5
chandelier_atr_mult = 2.5                  # C5：固定 2.5
chandelier_atr_floor = 0.8
time_stop_mfe_r = 0.5
cooldown_bars = 6
holiday_exit_time = "14:50"
trigger_confirm_updates = 3

[fuse]
disconnect_seconds = 30
disconnect_recover_seconds = 60
stale_seconds = 60
reject_limit = 3
spike_atr = 4.0
open_order_limit = 20
open_cancel_limit = 20

[execution]
settle_delay_s = 3
open_timeout_s = 5
open_max_reprice = 3
reprice_step_ticks = 1
exit_timeout_s = 5
exit_max_extra_ticks = 3
stop_timeout_s = 3
stop_extra_ticks = 2
abandon_dev_atr = 0.5

[roll]
oi_ratio = 1.1
confirm_days = 2
forced_offset_days = 5
broker_extra_days = 0                      # 使用者按期货公司要求填写

[regime]
ema_fast = 20
ema_slow = 60
slope_lookback = 5
atr_period = 20
adx_period = 14

[portfolio]
priority_base = 6
priority_weight = 0.2
score_weight = 0.8

[schedule]
preopen_day = "08:45"
eod = "15:15"
daily_report = "15:30"
preopen_night = "20:45"
night_post_close_min = 15

[alert]
webhooks_env = "ALERT_WEBHOOKS"            # 逗号分隔，第一个为主通道
heartbeat_url_env = "HEARTBEAT_URL"
dedup_seconds = 600
```

`config/universe.toml`

```toml
[pool]
core = ["c", "m", "RM", "MA", "TA", "v", "bu", "rb", "FG", "SA"]
extended = ["hc", "eg", "pp", "l", "fu", "SR", "cs"]
enabled_extended = []                      # 扩展品种通过 05 §7.4–§7.5 验证后才加入
disable_products = []

[rules]                                    # 02-risk.md §4.2
min_days_to_expiry = 30
liq_window_days = 20
liq_active = 100000
liq_exclude = 50000
feasible_atr_mult = 2.0
feasible_slip_ticks = 2
min_atr_ticks = 6
limit_lock_lookback_days = 3
limit_lock_exclude_days = 5
data_clean_days = 20
max_open_min_volume = 1

[correlation]                              # 02-risk.md §4.3
window_days = 60
merge_threshold = 0.7

[products.FG]                              # 其余 16 个品种同结构，取值见 02-risk.md §4.1
exchange = "CZCE"
sector = "黑色建材"
cluster = "玻璃纯碱"
limit_pct = nan                            # 涨跌停幅度，由实测 upper_limit / pre_settlement − 1 写入
```

乘数、最小变动价位、交易时段不写入配置：实盘取 `quote`，回测取 `data/contracts.json`（`01-data.md` §3.3）。

`config/strategies.toml`（参数取值与 `03-strategy.md` §5.3–§5.8 的表格逐项对应）

```toml
[A]
enabled = true
scale = "normal"                           # conservative | normal | aggressive
products = ["FG", "SA", "MA"]               # 默认品种见 03-strategy.md §5.9；扩展品种只能经预登记变体加入
max_slots = 2
priority = 2
allow_open = true
term_filter = "off"                        # off | veto | damp
tunable = ["N", "k_atr", "delta_atr", "m_vol"]
atr_sma_len = 100
oi_lookback = 3
oi_sma_len = 20
[A.params.conservative]
period = "h4"
N = 20
k_atr = 1.2
delta_atr = 0.3
m_vol = 1.5
oi_filter = true
oi_min = 0.5
regime = "same"                            # same | not_against | off
theta = 0.6
T = 18
[A.params.normal]
period = "1h"
N = 40
k_atr = 1.1
delta_atr = 0.2
m_vol = 1.3
oi_filter = true
oi_min = 0.0
regime = "not_against"
theta = 0.4
T = 24
[A.params.aggressive]
period = "1h"
N = 24
k_atr = 1.0
delta_atr = 0.1
m_vol = 1.1
oi_filter = false
oi_min = 0.0
regime = "off"
theta = 0.25
T = 36

[B]
enabled = true
scale = "normal"
products = ["c", "m", "rb"]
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
[B.params.conservative]
theta = 0.6
p_atr = 0.3
ref = "ema20"                              # ema20 | ema20_or_boll
W = 3
break_prev_high = true
max_entries = 1
T = 18
[B.params.normal]
theta = 0.4
p_atr = 0.5
ref = "ema20_or_boll"
W = 4
break_prev_high = true
max_entries = 2
T = 24
[B.params.aggressive]
theta = 0.25
p_atr = 0.8
ref = "ema20_or_boll"
W = 6
break_prev_high = false
max_entries = 3
T = 36

[C]
enabled = true
scale = "normal"
products = ["MA", "TA", "v", "rb"]
max_slots = 1
priority = 3
allow_open = true
term_filter = "off"
tunable = ["q", "L"]
boll_len = 20
boll_k = 2.0
bbw_rank_len = 250
trigger_atr = 0.2
m_vol = 1.2
invalid_q_add = 0.2
[C.params.conservative]
q = 0.15
L = 8
regime = "same"
theta = 0.6
T = 18
[C.params.normal]
q = 0.20
L = 6
regime = "not_against"
theta = 0.4
T = 24
[C.params.aggressive]
q = 0.30
L = 4
regime = "off"
theta = 0.25
T = 36

[D]
enabled = true
scale = "normal"
products = ["c", "m", "RM", "v"]
max_slots = 1
priority = 5
allow_open = true
term_filter = "off"
tunable = ["sigma", "rsi_long", "adx_max"]  # rsi_short 恒 = 100 − rsi_long，随 rsi_long 联动
boll_len = 20
rsi_len = 14
theta = 0.4                                 # D 的 FLAT 判定使用的 θ
trigger_bars = 3
stop_buffer_atr = 0.25
tp_r = 1.2
adx_exit_add = 5
[D.params.conservative]
sigma = 2.5
rsi_long = 20
rsi_short = 80
adx_max = 18
T = 12
[D.params.normal]
sigma = 2.2
rsi_long = 25
rsi_short = 75
adx_max = 20
T = 18
[D.params.aggressive]
sigma = 2.0
rsi_long = 30
rsi_short = 70
adx_max = 22
T = 24

[E]
enabled = false                            # 03-strategy.md §5.7 启用条件满足前不实现

[term]                                     # 03-strategy.md §5.8
theta_ry = 0.08
min_next_volume_ratio = 0.10
```

`config/costs.toml` 的结构见 `05-backtest-rollout.md` §7.2。

缺失值规则：`settings.toml`、`universe.toml`、`strategies.toml` 中不允许 `nan`（`limit_pct` 除外，未实测时该品种在回测中按"无涨跌停信息"处理并在报告中标注，实盘以 `quote.upper_limit/lower_limit` 为准）；`costs.toml` 的费率与保证金率允许 `nan`，处理规则见 `05-backtest-rollout.md` §7.2。

### 2.6 核心数据结构

全部模块共用以下结构，代码中统一定义在 `cta/models.py`。价格字段的口径：`Bar` 在复权序列中为复权价，在具体合约序列中为真实价格；`Signal.ref_price`、`Signal.stop_price` 为复权价（与信号序列一致）；`Fill`、`OrderIntent`、`PositionState` 中的价格一律为所交易具体合约的真实价格。

```python
@dataclass(frozen=True)
class Bar:
    product: str
    period: str                   # "1h" | "h4" | "1d"
    datetime: int                 # K 线起点，北京时间纳秒
    trading_day: int              # YYYYMMDD
    open: float
    high: float
    low: float
    close: float
    volume: int
    open_oi: int
    close_oi: int
    contract: str                 # 该 K 线所属具体合约（复权序列与具体合约序列均填写）

@dataclass(frozen=True)
class Signal:
    signal_id: str                # f"{strategy}:{product}:{bar_datetime}:{direction}:{kind}"
    strategy: str
    scale: str
    product: str
    period: str                   # 信号周期 "1h" | "h4"
    kind: str                     # ENTRY | EXIT
    direction: int                # +1 多 / -1 空（EXIT 为被平持仓的方向）
    bar_datetime: int
    ref_price: float              # 信号 K 线收盘价（复权）
    atr: float                    # ATR(1H,20)，复权序列
    stop_price: float | None      # ENTRY 必填（复权）
    stop_dist: float | None       # ENTRY 必填：d_sig = |ref_price − stop_price|，已按 §4.6 约束
    score: float                  # 0~1，用于同批排序
    reason: str

@dataclass
class OrderIntent:
    intent_id: str                # = signal_id；换月为 f"ROLL:{product}:{trading_day}"
    product: str
    symbol: str                   # 具体合约，禁止 KQ.m@/KQ.i@
    action: str                   # OPEN | CLOSE | ROLL
    direction: int
    ref_price: float              # 真实价格 = 信号 ref_price − adj（当前段 adj = 0）
    stop_dist: float              # OPEN 必填
    reason: str

@dataclass(frozen=True)
class Fill:
    order_id: str
    intent_id: str
    symbol: str
    direction: int
    offset: str                   # OPEN | CLOSE | CLOSETODAY
    price: float
    volume: int
    commission: float
    trade_time: int               # ns
    trading_day: int

@dataclass
class PositionState:
    product: str                  # "FG"
    symbol: str                   # "CZCE.FG509"
    strategy: str                 # "A"
    scale: str                    # "normal"
    direction: int                # +1 多 / -1 空
    volume: int                   # 恒为 1
    entry_price: float
    entry_time: int               # ns
    entry_trading_day: int
    entry_atr: float
    initial_stop: float
    stop: float
    r_price: float                # 1R 价格距离 = stop_dist
    r_money: float                # 1R 金额
    mfe_price: float              # 持仓以来最有利价格（多头即 HH，空头即 LL；持仓合约真实价格）
    mae_price: float              # 持仓以来最不利价格
    bars_held: int                # 已结算且有成交的 1H 根数
    phase: str                    # PENDING_ENTRY | INITIAL | BREAKEVEN | TRAILING | ROLLING | PENDING_EXIT | CLOSED
    phase_before_roll: str        # ROLLING 期间记录原阶段，否则为 ""
    signal_id: str
    order_ids: list[str]
    roll_count: int
    exit_reason: str              # STOP | BREAKEVEN | TRAIL | TIME | STRATEGY | HOLIDAY | GUARD | ROLL_ABORT | SIM_RESET | ""

@dataclass(frozen=True)
class RollEvent:                  # 信号序列换月（换月表口径）
    product: str
    trading_day: int
    old: str
    new: str
    gap: float

@dataclass(frozen=True)
class RollPlan:                   # 持仓换月计划（04-live-ops.md §6.2），回测与实盘由同一函数生成
    product: str
    decided_day: int
    execute_day: int
    old: str
    new: str
    forced: bool

@dataclass(frozen=True)
class SyncReport:
    symbol: str
    period: str
    rows: int
    first: int
    last: int
    dropped_nan: int
    overlap_diff: int
    gaps: list[tuple[int, int]]
    ok: bool
    error: str | None
```

`StrategyContext`（只读，定义于 `cta/strategies/base.py`）：

```python
class StrategyContext(Protocol):
    trading_day: int
    def bars(self, product: str, period: str, n: int) -> pd.DataFrame: ...   # 复权，只含已结算 K 线
    def atr(self, product: str, period: str, n: int = 20) -> float: ...
    def regime(self, product: str, theta: float) -> str: ...                  # UP | DOWN | FLAT，前一交易日日终结果
    def adx_d(self, product: str) -> float: ...
    def vol_ratio(self, product: str) -> float: ...
    def contract_series(self, contract: str, period: str, n: int) -> pd.DataFrame: ...  # 具体合约真实价格
    def price_tick(self, product: str) -> float: ...                         # 当前所交易具体合约的最小变动价位
    def position(self, strategy: str, product: str) -> PositionState | None: ...
    def term(self, product: str) -> float | None: ...                        # 年化展期收益，未启用或不可用为 None
```
