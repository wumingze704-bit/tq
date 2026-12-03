# 商品期货 CTA 系统 · 实盘工程化与部署

> 前置阅读：`00-overview.md`（全局约束、架构、核心数据结构）。

## 6. 实盘工程化细节

### 6.1 订单执行（Executor）

订单状态机：

```mermaid
stateDiagram-v2
    [*] --> NEW
    NEW --> SENT: insert_order
    SENT --> FILLED: volume_left == 0
    SENT --> CANCELING: 超时未成交
    CANCELING --> REPRICE: 撤单确认
    REPRICE --> SENT: 重新报价
    REPRICE --> ABANDONED: 超过次数或价格偏离
    SENT --> REJECTED: 废单
    FILLED --> [*]
    ABANDONED --> [*]
    REJECTED --> [*]
```

| 类型     | 报价                         | 超时 | 最大重报                       | 放弃条件                                                       |
| -------- | ---------------------------- | ---- | ------------------------------ | -------------------------------------------------------------- |
| 开仓     | 对手价                       | 5 秒 | 3 次（每次 +1 跳）             | 报单时现价偏离 `ref_price`（真实价）> `abandon_dev_atr`（0.5）× ATR，或重报次数用尽 |
| 策略平仓 | 对手价                       | 5 秒 | 不限（每次 +1 跳，上限 +3 跳） | 不放弃                                                         |
| 止损平仓 | 对手价 + 2 跳                | 3 秒 | 不限                           | 不放弃；价格被夹到涨跌停价时保持排队、不撤单（`02-risk.md` §4.6） |
| 换月     | 先平旧后开新；旧腿按策略平仓规则，新腿按开仓规则 | 5 秒 | 新腿 3 次 | 新腿放弃时视为平仓离场（`ROLL_ABORT`）                   |

- 本项目只用 `insert_order` / `cancel_order` 手工控制订单，不使用 `TargetPosTask`；同一合约不得混用两种控制方式。
- `insert_order` 与 `cancel_order` 只是排队，报文在下一次 `wait_update()` 时才发出。
- 成交判定：`order.status == "FINISHED"` 只表示订单不再活动，可能是成交、撤单或拒单；以 `volume_left == 0` 与 `order.trade_records` 判定成交，`last_msg` 记录原因。`wait_update(deadline=...)` 超时不代表已撤单，撤单以订单状态为准。
- 报单价格按 `price_tick` 取整，并夹在 `lower_limit` 与 `upper_limit` 之间。
- 报单只允许具体合约（禁止 `KQ.m@`/`KQ.i@`），开仓 `volume` 恒为 1；`cta/broker/tq.py` 在 `insert_order` 前断言两者。
- 平仓 offset：SHFE/INE 按 `pos_long_today`/`pos_long_his` 分别使用 `CLOSETODAY` / `CLOSE`；其他交易所使用 `CLOSE`。
- 幂等：`intent_id` 写入状态后再报单；`insert_order` 传入确定性 `order_id = f"{sha1(intent_id)[:12]}-{attempt}"`；重启后按该 `order_id` 查询订单状态，不重复报单。
- 集合竞价阶段不报单；开仓在时段开盘 `open_delay_seconds`（60）秒后执行，止损在连续竞价开始后立即执行。
- 开仓成交后按 `02-risk.md` §4.6"成交定止损"写入初始止损。
- 换月边界的信号：信号 K 线属于旧主力、而执行时 `underlying_symbol` 已是新主力时，`ref_price` 与 `stop_price` 先按该次换月的 `gap`（`01-data.md` §3.5 第 3 条）换算到新合约的真实价格（`ref_new = ref_old + gap`），再做偏离放弃判断与下单；回测与实盘使用同一换算函数（`05-backtest-rollout.md` §7.1）。
- 每笔成交记录 `ref_price` 与成交价之差（以跳计），按开仓/平仓/止损/时段首根分类，供滑点归因。

### 6.2 主力自动换月

信号序列（复权主连，由换月表指定的具体合约拼接）在换月表记录的换月日换月（`01-data.md` §3.5）；持仓合约的换月由本节规则单独决定，由 `cta/data/roll.py` 的 `roll_plan` 生成，回测与实盘共用同一函数（`05-backtest-rollout.md` §7.1）。两者之间持仓仍在旧合约，止损、MFE/MAE 均按旧合约真实价格管理。新开仓一律使用当时的 `underlying_symbol`。

| 步骤     | 时间                            | 内容                                                                                                                  |
| -------- | ------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| 判定     | 每个交易日 d 日终（15:15）      | 用具体合约日线 `close_oi`：KQ.m 在 d 的主力 ≠ 持仓合约，且 `close_oi_new ≥ oi_ratio（1.1）× close_oi_old` 在 d 与 d 的前一交易日均成立（`confirm_days = 2`）；或 d ≥ 强制期限 → 生成 `RollPlan` |
| 强制期限 | 交割月前一个月倒数第 (`forced_offset_days` + `broker_extra_days`) 个交易日 | 无论主力是否切换，持仓必须完成换月或离场；强制换月时新合约取当日 `underlying_symbol`，若与持仓合约相同则取到期晚于持仓合约的合约中前一交易日 `close_oi` 最大者 |
| 执行     | d 之后第一个交易日日盘首根 1H 结算后（T_end + `settle_delay_s`）开始；10:15 前未完成的腿在 10:30 后继续 | 平旧合约 → 开新合约，同方向 1 手 |
| 风控复核 | 开新腿前                        | 新合约单手保证金 ≤ L（`02-risk.md` §4.4）；持仓处于 `INITIAL` 时另需按迁移后止损距离计算的 `risk_money ≤ R_max`（`BREAKEVEN`/`TRAILING` 已锁定不亏，不复核风险金额）；不满足则只平不开（`ROLL_ABORT`） |
| 止损迁移 | 新腿成交后                      | `stop_new = stop_old + (fill_new − fill_old)`；`entry_price`、`initial_stop`、`mfe_price`、`mae_price`、`ladder_stop` 同步平移；`r_price`、`r_money` 不变；阶段回到 `phase_before_roll` |
| 数据     | 换月完成后                      | 订阅新合约 quote 与 1H，持仓相关序列切换到新合约                                                                     |

旧腿报单起到新腿成交止，持仓阶段为 `ROLLING`。旧腿未成交前仍按旧合约止损监控（止损触发则改为止损平仓并取消换月）；旧腿成交后到新腿成交前不持有仓位，不做止损监控；新腿放弃则记 `ROLL_ABORT` 并进入 `CLOSED`。

### 6.3 本地状态持久化与恢复

**存储**

| 文件                   | 内容                                                                                                    | 写入时机                                 |
| ---------------------- | ------------------------------------------------------------------------------------------------------- | ---------------------------------------- |
| `state/state.json`     | 账户风控状态、净值单位、峰值净值、持仓状态、策略内部状态、在途意图、冷却表、交易池、各序列最后处理 K 线 | 任一状态变化后立即写；另每 60 秒检查一次 |
| `state/state.json.N`   | 最近 10 份滚动备份                                                                                      | 每次写入前轮转                           |
| `state/journal.sqlite` | 流水表                                                                                                  | 事件发生时追加                           |
| `state/control.json`   | 人工控制命令                                                                                            | 由 `scripts/ctl.py` 写入                 |

`journal.sqlite` 表：

| 表              | 关键字段                                                                                                                        |
| --------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `signals`       | signal_id, strategy, scale, product, kind, direction, bar_datetime, ref_price, stop_price, score, accepted, reject_reason       |
| `orders`        | order_id, intent_id, symbol, direction, offset, limit_price, status, attempts, created_at, finished_at                          |
| `trades`        | trade_id, order_id, symbol, price, volume, commission, trade_time                                                               |
| `round_trips`   | product, strategy, scale, entry/exit 时间与价格, r_money, pnl, r_multiple, mfe_r, mae_r, slippage_ticks, exit_reason, bars_held |
| `equity_daily`  | trading_day, balance, nav, units, peak_nav, dd, margin, positions                                                               |
| `cashflows`     | trading_day, deposit, withdraw, units_delta                                                                                     |
| `events`        | time, level, type, detail（状态迁移、熔断、告警）                                                                               |
| `shadow_trades` | 被拒或暂停期间的虚拟交易                                                                                                        |

**启动恢复流程**

1. 读取 `state.json`；损坏时回退最近一份可解析的备份并告警。
2. 连接 TqApi，`wait_update` 直至账户、持仓、委托数据就绪。
3. 撤销上次会话遗留的全部活动委托。
4. 对账：

| 情况           | 处理                                                                                   |
| -------------- | -------------------------------------------------------------------------------------- |
| 柜台与本地一致 | 恢复；按离线期间已结算 K 线重算 MFE、保本与吊灯，止损取 max(本地止损, 重算值)（空头取 min）；若当前价已越过止损，立即按止损平仓 |
| 柜台有、本地无 | 标记 `ORPHAN`，按 `open_price ∓ 2 × ATR(1H,20)` 建立止损；风险超过 R_max 时立即平仓；CRITICAL |
| 本地有、柜台无 | 从 `get_trade` 成交记录补写平仓流水；查不到时按最近价补记；CRITICAL                    |
| 手数 > 1       | 平掉多余手数；CRITICAL                                                                 |
| `paper` 模式   | TqSim 为进程内账户，重启后为空仓：本地有持仓时按最新价记一笔虚拟平仓，`exit_reason = SIM_RESET`，不计入绩效与验收统计，不发 CRITICAL |

5. 回放离线期间已结算 K 线，更新 MFE、阶段、吊灯线与策略内部状态；离线期间产生的开仓信号全部作废，只在当前 K 线上重新判断。离线区间（上次心跳至本次启动）写入 `events`（type = `DOWNTIME`），供 `05-backtest-rollout.md` §7.6 的信号一致率剔除。
6. 对账完成前 `POSITION_MISMATCH` 熔断保持激活。

### 6.4 Webhook 异常告警

- 告警写入内存队列，由独立线程使用 `requests` 发送，主循环不阻塞；发送失败指数退避重试 3 次，仍失败写入 `events`。
- 支持多个通道（企业微信机器人、钉钉机器人、飞书机器人、Telegram Bot、通用 JSON），URL 来自环境变量，可同时配置主备两个通道。
- 同类型同品种告警 10 分钟内去重合并。

| 级别     | 事件                                                                                                                      |
| -------- | ------------------------------------------------------------------------------------------------------------------------- |
| CRITICAL | 断线超 30 秒、对账不一致、止损单无法成交、涨跌停封板持仓、账户进入 `HALT_NEW`/`FLATTEN`、进程异常退出、保证金风险度 ≥ 60% |
| WARN     | 废单、数据缺口、复权校验失败、换月失败、`CAUTION`、策略暂停、心跳延迟                                                     |
| INFO     | 开仓、平仓、换月完成、入池变化、日报、周报                                                                                |

日报（15:30、夜盘收盘后 15 分钟）内容：权益、净值、回撤、当日盈亏、持仓明细（品种、策略、方向、成本、止损、阶段、浮动 R）、当日成交、被拒信号数、交易池变化、系统健康（断线次数、最大延迟、内存）。

### 6.5 交易日调度

所有时间为北京时间，容器时区固定 `Asia/Shanghai`。

| 时间               | 任务                                                                                  |
| ------------------ | ------------------------------------------------------------------------------------- |
| 08:45              | 盘前自检：连接、账户、交易池、数据新鲜度；失败告警                                    |
| 08:55–09:00        | 无夜盘品种集合竞价，不报单                                                            |
| 09:00–15:00        | 日盘交易（含 10:15–10:30、11:30–13:30 休市）                                          |
| 15:15              | 日终：权益快照、净值单位、`E_ref`、全量数据同步、Regime 与日终类指标（ry、E 排名）更新、换月判定（`roll_plan`）、全部候选品种入池筛选（TqScenario 保证金试算只在此执行，全部候选合计限时 180 秒，超时品种用回退口径并告警 WARN） |
| 15:30              | 日报                                                                                  |
| 16:30              | 计划重启（释放内存、刷新登录；`paper` 模式不执行，见下文"守护与运维"）               |
| 19:00–19:30        | 天勤服务器运维时间：不计划重启、不同步数据、不新建连接；此时段内连接失败不计入熔断与登录失败次数 |
| 20:45              | 夜盘前自检                                                                            |
| 20:55–21:00        | 夜盘集合竞价，不报单                                                                  |
| 21:00–02:30        | 夜盘交易，按各品种 `trading_time` 判定收盘                                            |
| 夜盘收盘 + 15 分钟 | 夜盘报告、增量同步                                                                    |
| 03:00              | 计划重启（`paper` 模式不执行）、状态与流水备份                                        |
| 周末与节假日       | 进程保持运行，仅心跳；节前最后交易日执行节前处理（`02-risk.md` §4.6）                               |

交易日与夜盘有无一律以 `get_trading_calendar` 为准，不硬编码节假日。

### 6.6 云服务器部署方案

**部署方案（定案）**

影子盘与实盘一律部署在**东京云服务器**上，以 **Docker 容器**运行（本节 Dockerfile 与 docker-compose.yml）。本地开发机只做研究、回测与 `paper` 本地模拟。期货公司（徽商期货）已确认东京服务器 IP 可登录，程序化交易报备按"云服务器"填写（§6.7）。

| 用途       | 位置与形态                                                                 |
| ---------- | -------------------------------------------------------------------------- |
| 研究、回测 | 本地开发机                                                                 |
| 本地模拟   | 本地开发机，`scripts/supervise.py` 守护（不用 Docker）                    |
| 影子盘     | 东京服务器，Docker 容器 `cta-trader`，`MODE=shadow`                        |
| 实盘       | 同一台东京服务器、同一镜像，`MODE=live`；影子盘与实盘不同时运行            |
| 备用       | 东京服务器连通性验收不通过时，迁移至国内上海/杭州地域云主机，镜像与配置不变，影子盘计数重新开始并重新报备 IP |

选择 Docker 的原因：`restart: unless-stopped` 与健康检查在进程退出或假死时自动拉起；运行环境由镜像固定，不受主机系统升级影响；迁移服务器时同一镜像直接复用。

东京到国内的网络延迟（约 50–100 ms）对 1H 策略无影响，主要风险是跨境链路稳定性。连通性验收：影子盘连续运行 2 周，交易时段断线 ≤ 1 次/日，单次恢复 ≤ 60 秒，无因网络导致的止损延迟超过 10 秒。

**主机配置**

- 规格：2 核、内存 ≥ 4 GB、系统盘 ≥ 40 GB，Ubuntu 22.04/24.04 LTS；2 GB swap。
- 固定公网 IP（弹性 IP）：程序化交易报备登记该 IP，IP 变更前必须先向期货公司更新报备。
- Docker Engine + Compose 插件；`chrony` 时间同步（与北京时间误差 < 1 秒）；主机时区 `Asia/Shanghai`。
- SSH 仅允许密钥登录；`ufw` 仅放行 SSH 入站；不开放任何应用端口，`web_gui` 关闭。
- 主机层 `unattended-upgrades` 仅安装安全更新，自动重启关闭；交易时段不重启主机。
- 全市场交易池下的订阅规模：启动时订阅全部候选品种的主连 `KQ.m@` 1H 与 1D（入池规则 3~5、10 与 Regime 所需，`EXCLUDED` 品种也订阅，保证其数据持续更新、预热可完成）；`ACTIVE`、`WATCH` 与持仓品种另订阅当前主力与持仓合约的 quote 与 1H（`data_length` ≤ 8000）。交易池变化时在 15:15 日终任务中补订阅新进池品种的具体合约。合计约 150 个序列，容器内存上限 2 GB。
- 新进入候选的品种：先由日终同步补齐本地历史，满足预热（`05-backtest-rollout.md` §7.1）之前入池规则 10 判为 `EXCLUDED`（原因 `WARMUP`），不得开仓。
**Dockerfile**

```dockerfile
FROM python:3.11-slim
ENV TZ=Asia/Shanghai PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 1000 trader
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY cta ./cta
COPY backtest ./backtest
COPY scripts ./scripts
COPY config ./config
COPY frozen ./frozen
USER trader
CMD ["sh", "-c", "python -m cta.app --mode $MODE --frozen $FROZEN"]
```

**docker-compose.yml**

```yaml
services:
  trader:
    build: .
    image: cta-trader:latest
    container_name: cta-trader
    restart: unless-stopped
    env_file: .env
    environment:
      - MODE=${MODE:-shadow}
      - FROZEN=${FROZEN}
    command: ["sh", "-c", "python -m cta.app --mode $$MODE --frozen $$FROZEN"]
    volumes:
      - ./data:/app/data
      - ./state:/app/state
      - ./logs:/app/logs
      - ./config:/app/config:ro
    mem_limit: 2g
    healthcheck:
      test: ["CMD", "python", "scripts/healthcheck.py"]
      interval: 30s
      timeout: 5s
      retries: 3
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "5"
```

**守护与运维**

- 主循环每 30 秒写心跳文件 `state/heartbeat`；`healthcheck.py` 判定心跳超过 90 秒为不健康。
- 计划重启由应用在非交易时段主动正常退出，依靠 `restart: unless-stopped` 拉起。
- 本机运行（无 Docker）时由 `scripts/supervise.py -- <PY> -m cta.app ...` 守护：子进程退出 10 秒后重新拉起，PID 写入 `state/app.pid`，守护进程 PID 写入 `state/supervise.pid`；收到 `state/stop.flag` 时不再拉起并退出。`paper` 模式（TqSim 为进程内账户，重启即清空）不执行计划重启，异常退出后的恢复按 §6.3 的 `SIM_RESET` 处理。
- 主机 cron 每 5 分钟检查容器健康状态，连续不健康时执行 `docker restart` 并通过 Webhook 告警。
- 外部心跳：应用每 5 分钟向外部心跳监控地址发送一次请求，超时未收到即由外部服务告警，覆盖整机宕机场景。
- 每日 03:00 将 `state/`、`data/rolls/`、`journal.sqlite` 打包，保留 30 天，并同步至服务器外的存储。
- 日志按天切分，保留 30 天；日志中不输出密码、令牌与完整账号。

**启动参数**

- `python -m cta.app --mode <paper|shadow|live> --frozen frozen/<编号> [--dry-run]`。`paper`、`shadow`、`live` 缺少 `--frozen` 或 `SHA256SUMS` 校验失败时拒绝启动并以非 0 退出码退出；`live` 登录失败直接退出，绝不回退为模拟账户。
- `--dry-run`：连接、订阅、对账并运行主循环 `--minutes N`（默认 5）分钟；`Executor.submit` 只写日志不报单；结束后正常退出。
- 启动时校验 overlay（`00-overview.md` §1.6）；`candidate.conditional = true` 由冻结目录内的 `CANDIDATE.json`（`{"id", "conditional"}`，在 `SHA256SUMS` 覆盖范围内）给出，app 据此强制保守尺度与 `conditional_max_products`。

**环境变量（`.env.example`）**

```text
MODE=shadow
FROZEN=frozen/<候选编号>
TQ_AUTH_USER=
TQ_AUTH_PASSWORD=
TQ_BROKER_ID=
TQ_ACCOUNT_ID=
TQ_ACCOUNT_PASSWORD=
ALERT_WEBHOOKS=
HEARTBEAT_URL=
```

`.env` 权限设为 600，不纳入版本库。

### 6.7 合规与交易所规则

- 实盘前向期货公司（徽商期货）完成程序化交易报备：交易软件为 TqSdk（天勤量化），运行位置为云服务器（东京），登记固定公网 IP；策略类型为中低频趋势与反转，单品种 1 手。期货公司已确认东京服务器 IP 可登录。服务器或 IP 变更前先更新报备。
- 自成交：单品种只持有单向 1 手，不同时挂反向单，不产生自成交。
- 频繁报撤单：单品种每日开仓报单、开仓撤单均限制在 20 次以内（`ORDER_RATE` 熔断），远低于交易所监控阈值；平仓与止损委托不受此限，封板时保持排队不撤单。
- 个人账户不得进入交割月，强制期限见 §6.2。

### 6.8 人工控制

通过 `docker compose exec trader python scripts/ctl.py <cmd>` 写入 `state/control.json`，主循环每秒读取。

| 命令      | 作用                                         |
| --------- | -------------------------------------------- |
| `pause`   | 禁止新开仓，持仓正常管理                     |
| `resume`  | 解除 `pause`；在 `LOCKED` 状态下执行人工复位（仅 `paper`/`shadow`；`live` 中拒绝并提示按 `02-risk.md` §4.7 回到影子盘） |
| `flatten` | 全部平仓并进入 `LOCKED`                      |
| `status`  | 打印账户、持仓、状态机、熔断状态             |
