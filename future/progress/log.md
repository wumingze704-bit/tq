# 会话日志（只追加）

## 2026-12-01 准备指令（第 1~5 步）

- 指令：future/plan/00-准备-只发一次.txt（一次性准备），全程未提问、未跑回测、未下单。
- 第 1 步 环境：py -3.11 可用（C:\Users\32837\AppData\Local\Programs\Python\Python311\python.exe，3.11.9）；
  在 future/ 建 .venv；写 requirements.txt（tqsdk==3.10.6）与 requirements-dev.txt；pip 安装一次成功（限时 900 秒）；
  check_environment.py 输出 status=ready、tqsdk_version=3.10.6、in_virtualenv=true。提交 d605639。
- 第 2 步 git 与快照：future/ 已在仓库中（仓库根 = 本仓库，分支 develop，remote origin），沿用；写 .gitignore；
  旧文件留档提交 5b354c3（future: 准备前快照（旧文件留档））。
- 第 3 步 提取旧实测并删除旧文件：从 docs/research/SETUP_DONE.md、progress_setup.md 摘录 13 条 TqSdk 行为实测事实
  写入 progress/decisions.md（均标注"来源：旧实测，未复测"）；删除 future.md、design-review.md、conftest.py、docs/、
  cnfut/、scripts/、tests/、artifacts/、probe_*.json、probe_result_*.json。提交 b6836ec。
- 第 4 步 工程骨架与配置：按设计 §2.4 建 cta/、backtest/、scripts/、tests/、runs/、frozen/ 与 55 个模块 docstring；
  config/ 四份配置按 00-overview.md §2.5 与 05-backtest-rollout.md §7.2 逐字落地（17 品种、费率与 limit_pct 为 nan）；
  写 conftest.py、pytest.ini、.env.example；pytest 1 passed。提交 b14f79e。
- 第 5 步 进度系统与自检：建 progress/{ledger.json,STATUS.md,log.md,reviews.md,decisions.md,approvals/,probe/,data_manifest/,rounds/}，
  setup_progress.md 内容并入本日志与 ledger.setup_steps 后删除；实现 scripts/verify_progress.py（V1~V18）、
  scripts/check_rules.py（R1~R16）、scripts/guard_run.py、scripts/job.py、scripts/net_preflight.py；新增 4 个测试文件
  （含 guard_run 超时 124、job 超时标记、net_preflight 缺凭据退出码 2）；pytest 35 passed，两个脚本均通过。
## 2026-12-01 准备指令（第 5 步补充）

- V7 的判定调整为"future: 提交不得触及 progress/approvals/ 下的任何内容，但允许 .gitkeep 目录占位"：
  第 5 步提交 0cacdee 为保留 approvals/ 目录带入了 .gitkeep（否则克隆后目录消失、使用者无处放批准文件）。
  真实批准文件（APPROVE_LIVE_*.txt）与其余内容仍由 V7 拦截，tests/test_verify_progress.py 有对应 FAIL 用例。

## 2026-12-01 准备指令（第 9 步收尾）

- 全绿检查（经 guard_run）：pytest 36 passed；scripts/check_rules.py 违规 0 警告 0；scripts/verify_progress.py FAILURES 0。
  last_green_commit = 7551374。
- 凭据：TQ_AUTH_USER / TQ_AUTH_PASSWORD 在用户环境变量中可用（只检测存在性，未读出、未打印、未写入）。
- 时间：北京时间 19:06，落在规则页 K12 的 18:55–19:35 运维时段 → 本会话不执行任何联网步骤，
  第 6 步（TqSdk 实测）、第 7 步（原始快照）、第 8 步（留出集）标 deferred，下次会话自动重试；未记 B-CRED、未记 B-NET。
- ledger：setup_steps 1~5、9 = done，6~8 = deferred；setup_done = true；stage = build。
- 未执行 git push（同一联网时段限制），remote 已记录，下次会话补 push。
## 2026-12-01 任务1 基础与数据层（0-总控调度）

- 开场检查：环境 ready（Python 3.11.9 / TqSdk 3.10.6）；工作区干净；`job.py status` = no jobs；
  凭据 TQ_AUTH_USER / TQ_AUTH_PASSWORD 可用（只检测存在性）；北京时间 19:08 处于 18:55–19:35 运维时段 → 本会话不做联网步骤；
  setup_steps 6~8 为 deferred 但无法在运维时段补做，故按三.5 执行任务 1 的离线部分。
- 交付（提交 87e454f、e7f9006）：
  - `cta/config.py`：settings/universe/strategies/costs 四份 TOML 的键名、类型与取值校验；C2–C7 不可变约束（错误信息带约束编号）；
    `FROZEN_FILES`（设计 §1.6 清单，展开 `cta/strategies/*.py` 为具体文件以匹配 verify_progress V15）；`verify_sha256sums`；
    `load_research` / `load_runtime`（冻结 + `overlay_*.toml` 只收紧）/ `load_config`（V11 入口）。
  - `cta/models.py`：§2.6 的 8 个数据结构，字段名与顺序逐字一致。
  - `cta/clock.py`：`TradingCalendar`（交易日历、节假日天数）、`TradingHours`（quote.trading_time 解析、夜盘跨午夜）、
    `BarClock`（T_end、settle 时刻、时段末尾/首根、1H 槽位、已到期槽位）、数据驱动 H4 分组。
  - `cta/indicators.py`：SMA/EMA/Wilder ATR/Donchian（不含当前根）/Keltner/BOLL+BBW/BBW 分位/ADX/RSI/槽位归一量能。
  - `cta/regime.py`：UP/DOWN/FLAT + ADX，`align_to_next_trading_day` 实现"d 的结果作用于 d 之后第一个交易日"。
  - `cta/data/`：`store.py`（原子写入、meta、contracts、rolls、calendar）、`sync.py`（填充行/正在形成行/NaN 行剔除、重叠核对、缺口）、
    `roll.py`（换月表、加法前复权、复权一致性、真实价格日收益、`roll_plan`）、`bars.py`（H4/1D 合成、§3.7 质量校验、复权一致校验）、
    `term.py`（年化展期收益、次主力、流动性保护、veto/damp）。
  - `scripts/sync_data.py`：`--from-raw` 构建本地库并写数据报告（含 c6 槽位抽查与复权相关系数），`--live-pull` 短会话增量同步。
- 复核：pytest 150 passed（guard_run 900 秒）；check_rules 违规 0 警告 0；verify_progress FAILURES 0。
  缺陷 D-01/D-02/D-03 均 CLOSED（修复提交 e7f9006）；无设计变更。
- ledger：tasks."1".status = in_progress，c1/c2/c3/c7 = pass，c4/c5/c6 = blocked（新增 blocker B-SNAP，owner=ai）。
  下一步：下次会话（运维时段之外）先让 00 指令补做第 6~8 步，再继续任务 1 的 c4–c6。
- 未执行 git push（运维时段不联网），下次会话补 push。



## 2026-12-01 任务2 风控与组合（进行中，0-总控调度）

- 开场检查：北京时间 19:30 落在 K12 运维时段 18:55–19:35 → 本会话不执行联网步骤，setup_steps 6~8 仍 deferred；
  `job.py status` = no jobs；工作区接收前次提交后干净（HEAD=acb0934），pytest 150 passed、check_rules 0/0、verify V1–V18 PASS，
  `last_green_commit` 更新为 acb0934。
- 任务 1 的 c4–c6 仍因原始数据快照（B-SNAP）无法执行 → 按三.5 转做任务的离线部分。
- 任务 2 已交付（本轮）：`cta/universe.py`（§4.2 八条规则、封板判定与剔除倒计时、§4.3 板块/簇限额与 60 日相关性复核、
  MarginSource 抽象：回测真实价格口径 / quote.margin 回退 / TqScenario 失败回退告警）、`cta/risk.py`（§4.5 十五项顺序校验、
  §4.4 槽位 min 收紧、批内保证金与 Heat 累计、占用/释放/成交/平仓/保本记账）。
  测试：`tests/test_universe.py`（16 项）、`tests/test_risk.py`（20 项），均离线。

- 本轮继续交付：`cta/stops.py`（§4.6 状态机与保本/吊灯/时间止损/节前/触发确认/冷却/换月平移）、
  `cta/guard.py`（§4.4 净值单位、§4.7 五态状态机与重新武装、单日亏损、策略连亏、风险度降仓）、
  `cta/fuse.py`（§4.8 七种熔断）、`cta/strategies/base.py`（§5.1 接口与信号状态机）、
  `cta/portfolio.py`（§5.10 七条仲裁规则、§5.11 尺度切换、影子账本）。
  测试新增 `tests/test_stops.py`(20)、`test_guard.py`(12)、`test_fuse.py`(10)、`test_strategies_base.py`(8)、
  `test_portfolio.py`(12)、`test_trade_path.py`(2，验收 c4 端到端)。
- 复核：pytest 249 passed（guard_run 900 秒）；check_rules 违规 0 警告 0；verify_progress V1–V18 全 PASS。
  七个新模块均无 tqsdk 导入（Select-String 无命中）。无新缺陷、无设计变更、无研究判定受影响。
- ledger：tasks."2" = done，c1–c4 全 pass；last_green_commit 待本轮提交后更新。
- 未执行联网步骤（K12 运维时段），setup_steps 6~8 仍 deferred，任务 1 的 c4–c6 仍 blocked（B-SNAP）。


## 2026-12-01 准备补做第 6~7 步（0-总控会话）

- 开场：HEAD=c468eaa 与 last_green_commit=daca7e9 不一致 → 全量自检 `249 passed`、check_rules 0/0、V1–V18 PASS，
  `last_green_commit` 更新为 c468eaa；`git pull --rebase` 已是最新；凭据 TQ_AUTH_USER / TQ_AUTH_PASSWORD 可用（只检测存在性）；
  `job.py status` = no jobs；北京 19:49 不在 K12 运维时段，故按 0-总控 三.0 补做第 6~8 步。
- 缺陷 D-04 / D-05（提交 01c6522）：net_preflight 非交易时段判据改为「行情更新 或 K 线数据到达」；
  check_rules 的 R12 不再把 `scenario_insert_order` 当真实委托。修复后 `net_preflight: ok (kline)`。
- 第 6 步完成：新写 `scripts/probe_tqsdk.py`（P1~P10，逐项经 guard_run 单项运行），
  结果 `progress/probe/probe_20261201.json` 全部 ok；P3 实测的 limit_pct 写入 `config/universe.toml` 的 17 个品种。
  设计变更 DC-01~DC-06 记入 `progress/decisions.md` 并同步修改 design/01-data.md、design/02-risk.md。
- 第 7 步：新写 `scripts/snapshot_raw.py`（清单续跑、单品种子进程 900 秒、CZCE 有效区间截取、原子写、只存已结算 K 线）；
  先单独跑 c（74 个文件 / 35 个合约 / 0 失败），随后以后台作业 `snapshot`（pid 40808，timeout 21600）跑其余 16 个品种。
  作业未完成：第 7 步 in_progress、第 8 步 pending，B-SNAP 保持 open。
- 复核：`pytest` 252 passed（guard_run 900 秒）、`check_rules` 违规 0 警告 0、`verify_progress` V1–V18 全 PASS（FAILURES 0）。


## 2026-12-01 使用者授权：费用占位值（DC-07）

- 使用者尚未开立期货账户，明确要求"按普遍标准值填写"。取值不使用编造数字，而是由 2026-12-01 P3 实测的
  具体合约 `quote` 反算：手续费 = `quote.commission`（元/手，1.0–3.2），保证金率 = `margin / (pre_settlement × 乘数)`
  （0.06–0.16），`fee_type = per_lot`，`fee_markup`/`margin_markup` 仍为 1.0。写入 `config/costs.toml` 17 个品种。
- B-FEE 保持 open（owner=user）：期货公司实收通常更高，开户后必须替换，否则 R-P 不能冻结。偏差与影响写在 decisions.md DC-07。
- 复核：pytest 252 passed、check_rules 0/0、verify_progress V11 通过、FAILURES 0。
- 快照作业 `snapshot` 仍在运行（清单 100+ 文件、0 失败），第 7 步保持 in_progress。


## 2026-12-01 第 7 步快照完成 + 第 8 步留出集（0-总控会话续）

- 作业 `snapshot` 于 20:23 启动、22:16 结束（exit 0）：17/17 品种 ok，清单 1041 个文件、0 失败、SHA256 全部一致，
  `data/raw/20261201` 共 75 MB（1h 503、1d 520、rolls 17 + contracts.json + calendar.csv）。
- 核对：每个品种的 `KQ.m` 1H/1D 与 `KQ.i` 1D 齐全；核心 10 品种换月表 21–44 个合约的 1H/1D 全部成功。
- 复核中发现并修复两个缺陷：
  - **D-06**：`cta/clock.py` 纳秒↔北京时间差 8 小时（`_EPOCH` 用 UTC 零点），影响 `resample_h4`/`assign_trading_day`/`stops.py`；
    修复 + 新增固定实测值测试（`0010271`、`f0602f9`）。真实数据验证：夜盘 21:00/22:00 柱归属下一交易日，H4 每日 3 根。
  - **D-07**：`.gitignore` 的 `data/` 规则误排除 `cta/data/`，数据层 6 个源码文件从未入库；改为 `/data/` 等根目录规则并补提交（`f0602f9`）。
- 第 8 步：snapshot_end = **2026-12-01**；holdout = **2026-06-01 ~ 2026-12-01**（`used=false`）；research_end = **2026-05-29**，写入 ledger.data。
- 复核：pytest 253 passed、check_rules 0/0、verify_progress V1–V18 全 PASS（FAILURES 0）。


## 2026-12-01 任务1 c4–c6 完成（数据层用真实快照验收；DC-08）

- 开场检查：HEAD=ee640f8 与 last_green_commit=f1aad9d 不一致 → 全量自检 `253 passed`、check_rules 0/0、
  verify_progress V1–V18 全 PASS，更新 `last_green_commit`（提交 25a08cd）；`job.py status` 快照作业 done（exit 0）；
  `check_environment.py` ready、TqSdk 3.10.6；凭据 TQ_AUTH_USER/TQ_AUTH_PASSWORD 可用（只检测存在性）；北京时间 22:24 不在 K12 运维时段。
- 缺陷 D-08（本次核心）：复权序列原以 `KQ.m@` 1H 为价格来源，与具体合约真实价在段内相差 1–2 跳（10%~25% 行）、
  `KQ.m` 零成交行带陈旧价（2023-04-10 TA 6260 vs 5906）、换月日 `KQ.m` 领先换月表 1 天，导致 §3.5 第 7 条的
  ≤0.5 跳门禁 17/17 品种不通过（最大 661 跳），c5 无法验收。
- 设计变更 DC-08：信号序列改由**具体合约 1H 按换月表逐交易日拼接**（`RollMap.spliced`），再按 gap 做加法前复权；
  `volume == 0` 行不进信号序列并计入报告；`KQ.m` 只保留换月表来源/实时/校验用途。新增
  `RollMap.splice_diagnostics`、`RollMap.roll_alignment`；设计 01-data §3.2/§3.5/§3.9、04-live-ops §6.2、00-overview §2.6 同步。
- 缺陷 D-09：`scripts/sync_data.py` 缺 `sys.path` 引导（必须设 `PYTHONPATH=.` 才能跑，而设了又会让
  `test_verify_progress::test_all_pass` 误导入真实 `cta.config` 而失败）。已按 `snapshot_raw.py` 的方式修复。
- `scripts/sync_data.py --from-raw data/raw/20261201`（guard_run 1800s）：1023 个 K 线文件、0 失败、核心 10 品种齐全；
  17 品种复权序列 248,635 行、`max_error_ticks = 0.0`、`KQ.i@` 相关系数 0.9737–0.9961（无 WATCH）；
  无成交行剔除 837；`missing_days = 0`；换月核对 301 次、2 次与 `KQ.m` 拼接日不一致（TA/m 20230410）；
  交易日与槽位抽查 400 根、0 错。报告写 `data/meta/report_20261201.json` 与 `progress/data_manifest/`。
- 复核：`pytest` 257 passed（guard_run 900s）、`check_rules` 违规 0 警告 0、`verify_progress` FAILURES 0；任务 1 记为 done。


## 2026-12-01 任务3 开工：成本模型（设计 §7.2）

- 按第三节判断：tasks.1 done、tasks.2 done → 执行 `plan/3-回测引擎.txt`，ledger.tasks."3" 标为 in_progress。
- 新增 `backtest/costs.py`：三种情景（基准/压力/极端）的滑点与手续费倍数、`per_lot` 与 `ratio` 两种口径、
  平今按交易日（由调用方传 `is_close_today`）、`roundtrip_fee = open + max(close, close_today)`、
  费率/保证金率缺失时回退快照 `contracts.json` 并标注 `fee_source`/`margin_source`，以及 §7.2 的目标函数
  `objective` 与交易笔数惩罚 `penalty_trades`。
- 新增 `tests/test_costs.py`（13 个用例）：情景倍数、时段首根额外滑点、成交价方向、按手/按额手续费、平今标志、
  最坏往返费用、缺失回退与来源标注、保证金额外倍数、非法情景、目标函数与惩罚。
- 附带修正：`cta/models.py::RollEvent` docstring 与 DC-08 对齐（换月表口径）。
- 下一步（下次会话继续）：`cta/broker/sim.py`（撮合）→ `backtest/engine.py` → `metrics.py` → `walkforward.py`
  → `montecarlo.py` → `verify_tq.py` → `run.py` 与 `tests/fixtures/dummy_strategy.py`，然后 c1–c6 验收。


## 2026-12-01 任务3 回测引擎（完成）

- 执行：3-回测引擎（c1–c6 全部 pass）。
- 交付：`cta/broker/base.py`、`cta/broker/sim.py`、`backtest/engine.py`、`backtest/metrics.py`、
  `backtest/walkforward.py`、`backtest/montecarlo.py`、`backtest/verify_tq.py`、`backtest/run.py`、
  `tests/fixtures/dummy_strategy.py` 与 6 个测试文件。
- 机械复核：pytest 310 passed；check_rules 违规 0 / 警告 0；verify_progress V1–V18 全 PASS。
- 验收证据：c3 `runs/diag/normal-diagnostic-20261201-233705`（4 折、63 笔、data_end=20260529）；
  c4 两次运行 metrics/trades/equity 逐字节一致（`...-233926` vs `...-233955`）；
  c5 `progress/probe/verify_tq_20261201.json`（signal_match=1.0，窗口 20260201–20260529）。
- 缺陷：D-10、D-12、D-13、D-14、D-15 已关闭（提交 `3653293`）；D-11（verify_tq 窗口越界留出集）已修复。
- 状态：tasks."3" = done；stage 由 build 改为 research（任务 1、2、3 全部完成）。
- 提交：`14ee7e6`（撮合/引擎/指标）、`9ca256b`（WF/MC/verify/run）、`3653293`（验收与复核记录）。

## 2026-12-02（会话 2）

- 开场复核：check_environment ready（3.11.9 / tqsdk 3.10.6）、pytest 310→319→326→334 全绿（随改动递增）、
  check_rules 0/0、verify_progress V1–V18 PASS；凭据 TQ_AUTH_USER/TQ_AUTH_PASSWORD 可用、net_preflight ok。
- 任务 4 / R-A：
  - 实现策略 A（`cta/strategies/a_breakout.py`）+ 9 个单测；`StrategyContext.price_tick`（DC-09，提交 8ef13f2）。
  - 预登记 R-A（提交 4406218）、信号频率测算 59 个/23.92 个月（`progress/rounds/R-A_freq.json`）。
  - 首跑 `runs/R-A/auto-wf-20261202-071943` 暴露 D-01（WF 试验计数按折累乘，trials=12），修复（8a36296）后重跑。
  - 正式 run `runs/R-A/auto-wf-20261202-073343`：trials=3、selected_scale=normal，样本外 PF 0.380、盈亏比 0.488、
    胜率 43.8%、16 笔、CAGR 6.5%、最大回撤 13.9%、Calmar 0.47、Sharpe 0.43 → 主门槛三项不通过。
  - R-A 仍为 in_progress：压力/极端成本、参数平原、固定全池对照、TqBacktest 交叉验证待补跑后定稿（下一步）。
- 任务 4 / R-B：策略 B 实现 + 7 个单测（提交后随 R-A 一批）、预登记 R-B（提交 e6f94b1），WF 未跑。
- 任务 4 / R-D：策略 D 实现 + 7 个单测（提交 51a6271），未预登记、未跑。
- 新增工具：`scripts/signal_frequency.py`（预登记笔数测算）、`scripts/diag_round.py`（诊断批处理）。
- 复核：pytest 334 passed、check_rules 0/0、verify_progress PASS；D-01 CLOSED；DC-09 记录。
- 本会话因上下文预算停止；后台作业 `r_a_wf2` 已结束，无运行中作业。

## 2026-12-02（会话 3）

- 开场：check_environment ready（3.11.9 / tqsdk 3.10.6）；凭据可用；net_preflight ok；无运行中作业遗留。
- 发现并修复 D-16：WF 拼接净值在折界重置为 1.0、且用 `equity / 折首权益` 把定投当收益。
  复现测试 2 个 → 修复 `backtest/walkforward.py::stitch_equity`（提交 `9859643`）。
- R-A：作废旧运行 `auto-wf-20261202-073343`（void=D-16，试验仍计），重跑 `auto-wf-20261202-184700`
  （trials 3 → R-A 共 6，trials_used 6/40）：PF 0.380、盈亏比 0.488、胜率 43.8%、16 笔、
  CAGR −4.2%、最大回撤 10.4%、Calmar −0.41、Sharpe −0.99 → 三项主门槛不通过，等待诊断后定稿。
- 新增 `scripts/diag_summary.py`：跨品种 PF、趋势年/震荡年分组（核心池 θ=0.4，样本内起点起算）、
  参数平原与固定全池汇总；TqBacktest 交叉验证 signal_match 0.9945（12 个月、FG/SA/MA）。
- 诊断批处理 `r_a_diag2` 已启动（11 项，修复后代码）；提交 `4ffa188`。

- R-A 定稿：failed（压力 PF 0.323、盈亏比 0.488、16 笔；跨品种 0/3；极端成本 PF 0.244）。
  诊断 11 项完成（`progress/probe/R-A_diag_20261202.json`）；TqBacktest signal_match 0.9945。
  固定尺度诊断跳过样本内比较后，单项诊断 65 秒（提交 dae97fc）。
- 试验：trials_used 6/40（R-A 作废首跑 3 + 重跑 3）。下一轮：R-B `--scale auto`。

## 2026-12-02 会话 4（R-B、R-C、D-17、D-18；0-总控调度）

- 开场检查：北京时间 19:22 落在 K12 运维时段（18:55–19:35）→ 本会话不做任何联网步骤；`job.py status` 显示
  `r_a_diag4` 已完成（R-A 11 项诊断已入账）；HEAD 8ef1345 ≠ last_green_commit，重跑 pytest（337 passed）、
  check_rules（0/0）、verify（V1–V18 PASS）后把 last_green_commit 更新为 8ef1345（411ff48）。
- R-B：先复核对预登记（e6f94b1）与 `cta/strategies/b_pullback.py`。**运行前发现 D-17**（入场计数在
  `Regime` 经 FLAT 中断时未清零，违背设计 §5.4 第 6 条）：写复现测试后修复（5121438），并中止已启动的 WF 作业
  （PID 30644，作废目录已删除，不产生试验计数）。
  正式运行 `runs/R-B/auto-wf-20261202-192905`（trials=3、selected_scale=conservative、
  逐折 conservative/aggressive/conservative/conservative）：PF 0.9533、盈亏比 1.6947、胜率 36%、
  25 笔、最大回撤 2.67%、CAGR −0.03%。压力 PF 0.7105、极端 PF 0.5089；跨品种 2/3 > 1；
  跨环境最大回撤 1.45%/0.00%；蒙特卡洛 95 分位 6.11%。**判 failed**（PF、盈亏比、笔数三项不通过）。
- **诊断阶段发现 D-18**：`--scale selected` 时 `--perturb` 落在配置默认尺度块（normal），对实际逐折尺度无效
  （6 个扰动运行与基准逐位相同）。新增 `perturbation_scales()` 使 `auto/selected` 扰动三档同名参数（d3fdc53，
  2 个新测试），随后重跑 R-B 全部 9 项诊断、R-A 的 8 项扰动诊断（`runs/R-{A,B}`、`progress/probe/R-*_diag_*.json`），
  R-A 参数平原由「5.58% 仅记录」更正为「30.47% 不通过」（R-A 判定 failed 不变）。
- R-C：实现 `cta/strategies/c_squeeze.py`（设计 §5.5）与 `tests/test_strategy_c.py`（8 项，含截断/平移不变性、
  真实价格分母、箱体不被突破根抬高），pytest 348 passed、check_rules 0/0（024086c）；
  笔数测算 118 个信号 / 23.92 个月 → 约 133 笔（`progress/rounds/R-C_freq.json`）；预登记单独提交 6e6aa58。
  正式运行 `runs/R-C/auto-wf-20261202-201416`（trials=3、selected_scale=conservative）：
  PF 1.2441、盈亏比 1.0886、胜率 53.33%、45 笔、CAGR 2.45%、最大回撤 8.07%；压力 PF 0.9854、极端 0.8085；
  跨品种 3/4 > 1；参数平原不通过（q±20% 使 Calmar 由 0.304 转负）。**判 failed**（压力 PF、盈亏比、笔数三项不通过）。
- 复核：pytest 348 passed、check_rules 违规 0/警告 0、verify V1–V18 全 PASS；D-17、D-18 均 CLOSED；
  无设计变更；未作废任何已作出的研究判定。试验：trials_used 12/40（R-B 3、R-C 3）。
- 未执行：`git push` 与 R-B/R-C 的 TqBacktest 交叉验证（K12 运维时段不联网），下次会话补。


## 2026-12-02 研究 R-D 与收官（0-总控调度）

- 开场：环境 ready（Python 3.11.9 / TqSdk 3.10.6）；HEAD=f96c699 与 last_green_commit=3bc482d 不一致 →
  重跑三件套；`git pull --rebase` 失败（`Empty reply from server`，本会话不再 pull）；凭据可用，`net_preflight`
  返回 `ok (quote)`；北京时间 21:57 不在 K12 运维时段。
- 首轮 pytest 28 个失败（`proc.stdout=None`）已定位为未设置 `PYTHONIOENCODING=utf-8` 时子进程 GBK 输出导致
  父进程解码失败；设置环境变量后连续全绿（348 → 修复后 354 passed）。非代码缺陷。
- R-D（策略 D 均值回归）：
  - 实现校验发现并修复 **D-19**（ARMED 经过根数按滑窗内下标计算 → 回测永不触发；修复前信号频率 0 个，
    修复后 25 个）、**D-20**（`--perturb rsi_long` 未联动 rsi_short）、**D-21**（补 B/D 平移不变性测试），
    提交 87ad6ff；缺陷记录 43a4298。
  - 预登记 `progress/rounds/R-D.md`（ab6a3bb，哈希入账 3c9de7a），预计 27 个月约 28 笔。
  - 正式运行 `runs/R-D/auto-wf-20261202-221323`（auto、trials=3、selected_scale=normal、逐折 normal×4），
    入账 f49c68c。基准 PF 0.2277、盈亏比 1.0246、胜率 18.18%、11 笔、CAGR −1.57%、最大回撤 3.18%；
    压力 PF 0.1632、极端 PF 0.1168。
  - 诊断 9 个（stress、extreme、sigma/rsi_long/adx_max 各 ±20%、--no-universe），后台作业 r_d_diag 完成；
    汇总 `progress/probe/R-D_diag_20261202.json`：跨品种 0%（RM 0.525、c/m 0.0、v 无成交）、跨环境通过、
    蒙特卡洛 p95 5.04% 通过、参数平原最大下降 6.69%（基准 Calmar 为负，仅记录绝对值）。
  - TqBacktest 交叉验证 `progress/probe/verify_tq_R-D_20261202.json`：executed，c/m 12 个月，signal_match 1.0。
  - 判定 failed（压力 PF、胜率、跨品种一致、组合贡献不可验证）；不属于可设变体的原因。结果提交 2f86a41。
- 收官：无 passed/conditional 策略 → R-P 与 R-H 记 exhausted（留出集从未读取，`holdout.used` 置真以禁止后续误用）；
  写 `progress/CONCLUSION.md`（无可上线候选），`stage = closed`，重写 STATUS.md。
- 复核：pytest 354 passed（guard_run 900 秒）；check_rules 违规 0 警告 0；verify_progress V1–V18 全 PASS。
  无设计变更；D-19/D-20/D-21 均 CLOSED；未作废任何研究判定。


## 2026-12-02 D-22：WF 预热与 Regime 缺失口径修复、四轮重跑

- 现象：`warmup_bars()` 未被引擎调用；`_prepare` 在 `data_start` 截断历史，导致每个 WF 折前
  59 个交易日没有日线 Regime、27 个没有 ADX、16–17 个没有 1H ATR100、38 个没有 BBW250；
  `regime_labels` 又把缺失值记为 FLAT，使 `not_against` 与 D 在预热期误开仓。
- 修复（`3ec3905`）：保留折前历史给指标/Regime，只从折起点进入事件循环与记净值/定投；
  缺失 Regime 返回 None，A/C 的 `not_against`/`same` 与 D 在缺失时 GATED。新增 4 个回归测试；
  `pytest tests -q` 358 passed，`check_rules` 违规 0、警告 0。
- 重跑：R-A `auto-wf-20261202-231700`（7 笔、PF 0.156）、R-B `auto-wf-20261202-232414`
  （47 笔、PF 0.553）、R-C `auto-wf-20261202-233032`（34 笔、PF 0.371）、R-D
  `auto-wf-20261202-234053`（25 笔、PF 0.277）；四轮仍 failed。旧四个正式 run 全部 `void = "D-22"`，
  `trials_used = 27 / 40`。压力/参数平原/跨环境等诊断未重跑（旧诊断依赖无预热曲线，已作废）。
- 研究状态维持 `stage = closed`，无可上线候选。


## 2026-12-03 升级到第二代（M-升级）

- 指令：future/plan/M-升级到第二代.txt（由 0-总控 二.3 调用）。北京时间 18:57 起，处于规则页 K12 运维时段 → 未执行任何联网步骤；
  迁移与自检全部离线完成，未 push（下次会话补）。
- 第 1 步：stage=closed 允许升级；无 `state/*.pid`；H0 = 80ed07f（`future: 接收未提交改动`，吸收使用者交付的第二代设计与 plan 更新）。
- 第 2 步：写 `progress/migration_gen2.md`（第一代 stage、setup_steps、tasks、6 个轮次与 9 个 run、trials 27/40、候选、数据、结论文件、blockers）。
- 第 3 步：归档第一代研究到 `research.archive[0]`（含 void=GEN1 / gen=1）；`git mv` 四个轮次文档与 `CONCLUSION.md` 到 `progress/rounds/gen1/`、`progress/gen1/`；
  rounds 重置为第二代 10 轮；trials_used 保持 27、trial_budget 100、generation 2；candidate 重置；reviews.md 追加 D-GEN1。提交 2cdc248。
- 第 4 步：留出集按分支 1 处理（R-H 从未运行、`used=true` 是关闭锁，见 migration_gen2.md 证据）→ 区间 20260601~20261201 保留、used=false；
  data 升级为 snapshot_dirs/research_start/holdout_min_start/holdout_retry_after，交易日字段转整数。
- 第 5 步：任务重开（1: c8~c11；2: c5~c9；3: c7~c11；4: c1~c6；5: c1~c5），setup_steps 6/7 置 pending，stage=build，migration.from_schema=1，
  audit.verdict=none，B-FEE 关闭。提交 76c8c0c（migration.commit）。
- 第 6 步：verify_progress 增加 V19~V23 与 PENDING 规则；check_rules 增加 R17/R18 并扩 R9/R12 豁免；测试同步改写并新增用例。
  pending_checks：V21 → 任务 1 c8、R18 → 任务 3 c7。实跑：pytest 370 passed；check_rules 违规 0 / PENDING 3 / 警告 0；
  verify_progress FAILURES 0（V21 PENDING）。提交 d4cb29c。
- 第 7 步：schema_version=2、migration.done=true；预算测算 66 ≥ 24（8 轮 × 3）。
- 下一步：任务 1 c8（第二代配置），随后补做 S-准备 第 6、7 步。


## 2026-12-03 任务1 c8 第二代配置与模型（0-总控调度）

- 开场检查：环境 ready（Python 3.11.9 / TqSdk 3.10.6）；schema 2 且 migration.done=true；工作区干净；
  `job.py status` 全部作业已结束（无运行中作业）；凭据可用（只检测存在性）；北京时间 19:10 处于规则页 K12 的
  18:55–19:35 运维时段 → 本会话不做任何联网步骤，setup_steps 6~8 的联网部分继续 deferred（未记 B-NET/B-CRED）；
  按三.0 的第二条先执行任务 1 c8（c8 不依赖品种发现与快照）。
- 全绿基线：pytest 370 passed（经 guard_run）、check_rules 违规 0、verify_progress FAILURES 0；
  发现 pytest 必须在同一 shell 内带 PYTHONIOENCODING=utf-8，否则子脚本输出解码失败产生 38 项假失败（已在 reviews.md 记录）。
- c8 实现：cta/config.py 重写为第二代（§2.5 + §7.2 [broker] 规则 + §1.6 overlay 按"文件名.节名"收紧、FROZEN_FILES 补 fuse 与
  E/G/I/K）；config/ 四份 TOML 重写（删除全部第一代键，补 equity_ref_days/比例键/bt_lock_days/priority_base=9/pool 全市场结构/
  rules 与 correlation 新键/八策略三档参数）；cta/models.py 与 cta/strategies/base.py 按 §2.6 补齐 risk_period、risk_atr、
  ladder_step/ladder_stop、StrategyContext 三个方法；probe_tqsdk/sync_data 改读第二代 pool 键；其余模块的调用点补 gen2 字段。
- 测试：tests/test_config.py 与 test_models.py 改写为第二代断言（55 项全通过）；后续任务模块的 59 项断言按 M 第 6 步第 3 条
  标 `xfail(strict=False)` 并逐条登记 `migration.pending_checks`（任务 2 c5/c6/c9、任务 3 c7/c8）。
- 复核：pytest 301 passed / 59 xfailed / 23 xpassed；check_rules 违规 0、PENDING 3（R18）；verify_progress FAILURES 0
  （V11、V21 转 PASS）。提交 cfa61d0（future: 任务1 c8 第二代配置与模型）。未 push（K12 运维时段）。
- 下一步：联网补做 S-准备 第 6、7 步（全市场品种发现 + 新快照），随后任务 1 c9~c11，再进入任务 2/3/4。

## 2026-12-03（第二会话）：S 第 6 步 + 任务 1 c9

- 开场自检：pytest 301 passed / 59 xfailed / 23 xpassed；check_rules 违规 0、PENDING 3；verify_progress FAILURES 0。
  `last_green_commit` 由 b159330 更新为 54ce6a7（提交 9d934cf）。`git pull --rebase`：up to date。
- S 第 6 步：新增 `scripts/discover_products.py`（设计 §3.10）；修复 `probe_tqsdk` 第二代 pool 键（D-23）；
  P3 改批量订阅（D-24）；P1~P11 全部 ok；全市场 77 个品种、33 个满足 3 万元单手保证金 ≤ 5,000；
  SA 的 `limit_pct` 由 0.071 修正为 0.07。提交 748c47b、de69554。
- 任务 1 c9：`config/universe.toml` 生成 77 个 `[products.*]`（exchange/sector/cluster/limit_pct），
  表外 13 个品种的归类写入 decisions.md；`tests/test_config.py` 新增 `test_all_discovered_products_present`。
- S 第 7 步：`job.py start snapshot`（`--date 20261203 --products-file progress/probe/products_20261203.json`，
  timeout 43200）。首次启动因 `--products-file` 解析缺陷立即失败（D-25，已修复），20:07:46 重启后运行中（pid 48508）。
- 复核：pytest 302 passed / 59 xfailed / 23 xpassed；check_rules 违规 0、PENDING 3（R18）；verify_progress FAILURES 0。

## 2026-12-03 东京服务器接入核查（使用者提供的配置）

- 本机 `C:\Users\32837\.ssh\config` 已有 `Host tokyo` 条目，补显式 `Port 22`；私钥 `C:\Users\32837\.ssh\trade.pem`
  ACL 仅 SYSTEM / Administrators / 本人，符合 OpenSSH 要求。
- `ssh -o BatchMode=yes -o ConnectTimeout=15 tokyo` 成功（无口令交互）：`ubuntu@VM-0-12-ubuntu`，
  Ubuntu 26.04 LTS、x86_64、2 核 / 3.6 GB 内存 / 根分区 36 GB 可用，系统时区 CST，chrony `active`，sudo 免密。
- 出口公网 IP 实测 `124.156.217.239`，与固定公网 IP 一致（程序化交易报备与 `SHADOW_TARGET.json` 用该地址）。
- 服务器上已有第一代遗留：`~/trade`（8.0 G，git 仓库，HEAD fb422fd）、`~/trade-venv`（1.6 G）、`~/repos` 等；
  影子盘/实盘部署不得覆盖或复用这些目录，将使用独立目录。
- 缺口：Docker Engine 与 Compose 插件未安装（规则页第八节第 4 条列为使用者本人操作）。
- 2026-12-03 20:20（使用者明确授权由 AI 代办，本条为对第八节第 4 条的显式例外记录）：
  经官方脚本安装成功——Docker Engine **29.10.1**、Compose **v5.8.1**、containerd v2.4.2、runc 1.5.3；
  `docker.service` active + enabled；`ubuntu` 已加入 `docker` 组（新会话免 sudo）；服务端 driver=overlayfs、cgroup=systemd。
  安装前核查：服务器上有第一代 `trade.dashboard`（pid 837034，已运行 8 天）与 tmux 会话 `trade`，安装后**仍在运行、未受影响**；
  根分区由 36 G 可用降至 35 G 可用。chrony 同步正常（stratum 3）。
- 仍未做（属于使用者本人）：程序化交易报备与入金、服务器 `.env`、`progress/approvals/SHADOW_TARGET.json`、批准文件。

## 2026-12-03 授权范围修订与数据异地备份

- 按使用者书面授权，修订 `plan/0-总控-每次发这个.txt`：第七节第 6、7 条只针对 B 类；
  第八节改为 A 类（AI 代办：SSH 客户端、服务器系统层与只读诊断、备份归档、空 `.env.example`、本项目进程启停）
  与 B 类（仍本人：凭据、`[broker]` 费率、`approvals/`、报备与资金、`capital_cny`、解除 halted、机器电源、发送 00）。
  边界不变：C1、C8、K13、各阶段闸门均未放松；本次修订记入 decisions.md。提交 6393a8f。
- 按 A4 完成首次异地备份：`data/raw/20261201` 打包为 `data/backup/raw_20261201.zip`（21.6 MB），

## 2026-12-04（会话 5）任务2 c5~c9 第二代改写

- 开场：环境 ready（Python 3.11.9 / tqsdk 3.10.6）；工作区干净，HEAD=55e568c；复核全绿后把
  `last_green_commit` 更新为 55e568c（提交 05b0947）。
- 说明：本次初跑 pytest 出现 40 个失败，原因是每次命令是新 shell、PYTHONUTF8 未生效导致子进程输出按
  gb2312 编码被按 utf-8 解码（UnicodeDecodeError → stdout=None）。按规则页第六节第 1 条在同一条命令内
  设置环境变量后全绿，属环境问题、非代码缺陷，未记 D-xx。
- 交付（按检查项逐个提交）：
  - c5（d32065d）：`cta/universe.py` 第二代——L = per_lot_margin_pct × E_ref；规则 2 滞回
    （pool_margin_exit_mult、pool_exit_days，前一日状态为输入）；规则 4 = pool_feasible_ratio × R_max；
    新增规则 9（交易所权限 / 排除与禁用品种）与规则 10（预热 WARMUP）；封板容差按 limit_lock_tol_ticks（2 跳）；
    `correlation_pairs` 改为两两限制、不传递合并；`BacktestMarginSource` 用 broker_margin_rate（含 margin_add），
    `QuoteMarginSource` 按 quote.margin × (1 + margin_add / 交易所保证金率) 回退。测试重写 20 项。
  - c6（704b89f）：`cta/risk.py`——RiskContext 增加 `equity_ref` 与 `correlation_pairs`；档位、第 7 条 L、
    第 9 条 R_max 全部比例化（NORMAL per_trade_pct、CAUTION caution_r_pct）；第 11 条只要求 min_stop_ticks；
    第 6 条接入相关对；新增 `margin_over_cap`（WARN，不平仓）。test_risk 23 项。
  - c7（c3c96b4）：`cta/stops.py`——`on_bar_close(..., atr_updated=)`：risk_period=h4 的吊灯 ATR_r_now 只在
    H4 结算更新；新增 `ladder_price`（仅 BREAKEVEN 后、k≥2 生效、单调），换月时 ladder_stop 同步平移；
    test_stops 新增 5 项、test_trade_path 补 h4 与阶梯两条端到端路径。共 29 项通过。
  - c8（7250679）：`cta/guard.py`——`on_day_close` 维护 equity_eod 并算 E_ref = min(当日, 近 N 日均值)；
    新增 `guard_peak_nav` / `guard_dd`（状态机与 FLATTEN 按风控峰值判定，绩效 dd 不变）；LOCKED 满
    bt_lock_days 后 `_sim_reset`（写 flatten_events）；`shadow_r_total`；快照补字段。test_guard 16 项。
  - c9：`cta/portfolio.py`——并列排序补品种代码字典序、`record_scale` / scale_usage；
    `cta/strategies/base.py` 增加 `set_scale`（只换参数不重置状态）。test_portfolio 14 项。
- 清理：`migration.pending_checks` 移除 owner_task = "2" 的 31 项（60 → 29，剩余 R18 与任务 3 的项）。
- 复核：pytest 379 passed / 28 xfailed / 7 xpassed；check_rules 违规 0 / PENDING 3 / 警告 0；

## 2026-12-05 任务3 c7（预热与样本边界）

- 开场：环境 ready（Python 3.11.9 / TqSdk 3.10.6）；schema 2、migration.done；工作区干净；凭据可用（只检测存在性）；
  无运行中后台作业；全绿基线 pytest 379 passed / 28 xfailed / 7 xpassed、check_rules 违规 0 / PENDING 3（R18）、
  verify_progress FAILURES 0；`last_green_commit` 更新为 30881ac。
- c7（修复 D-GEN1）：engine 拆分 history_start / trade_start、事件时间线从最早数据推进、trade_start 前信号 PRE_TRADE、
  净值/定投/盯市只在 trade_start 后；`ctx.warmed()` 与入池规则 10 按 warmup 完成日；walkforward 样本外整段连续运行、
  折边界只 set_scale、缓存键（提交+配置+数据清单）；costs 落实 §7.2 `[broker]` 规则。
- 测试：新增 tests/test_warmup_boundary.py（5 项，含回归对照）、test_walkforward 连续样本外与缓存键各 1 项；
  R18 通过并从 migration.pending_checks 移除。
- 复核：pytest 386 passed / 21 xfailed / 14 xpassed；check_rules 违规 0 / PENDING 0 / 警告 0；verify_progress FAILURES 0。
- 提交：见下一条提交（`future: 任务3 c7 ...`）。
  verify_progress V1~V23 全 PASS、FAILURES 0。无新缺陷、无设计变更、未作废研究判定。
- ledger：tasks."2".status = done（c1~c9 全 pass）；stage 保持 build，下一项为任务 3（c7~c11）。
- 提交：`e7692d8`（c7 实现与测试）、`fd72abd`（last_green_commit = e7692d8）；工作区干净。
- `git push origin develop` 失败：`Recv failure: Connection was reset`（未使用 force；下次会话重试）。
- 上下文预算接近上限，按 0-总控 第四节第 7 条停止；下一次继续任务 3 c8（撮合补充与 test_sim_broker 改写）。



## 2026-12-05 任务3 c8（撮合补充，第二代）

- 开场：环境 ready（Python 3.11.9 / TqSdk 3.10.6）；schema 2、migration.done；工作区干净，HEAD = 3bfabb2；
  全绿基线 pytest 409 passed / 12 xpassed（56.6 s）、check_rules 违规 0 / PENDING 0 / 警告 0、verify_progress FAILURES 0；
  `last_green_commit` 更新为 3bfabb2（提交 798ce37）。无运行中后台作业；凭据未使用（本次全离线）。
- c8 实现（设计 §7.1、§6.1、§4.6、01-data §3.7）：
  - `cta/data/roll.shift_price_across_roll`：换月边界 `ref_new = ref_old + gap`，回测与实盘共用；
    engine 在每根开盘撮合前把“旧合约挂单、执行根已换新主力”的 `OPEN` 意图换算并重新排队（`stats.roll_ref_shift`）。
  - `cta/broker/sim.is_open_at_limit`：开仓方向开盘价距涨跌停 ≤ `open_limit_abandon_ticks`（1）跳 → ENTRY_ABANDON；
    封板判定统一使用 `limit_lock_tol_ticks`（2 跳，开仓 / 平仓 / 止损三条路径）。
  - 每根 1H 结算改为先按收盘价盯市并迁移 AccountGuard 状态、再仲裁（`_mark()` 前移，设计 §4.7 权益计算频率）。
  - 新增 `cta/data/quality.suspicious_jump_days`（max(`limit_pct`×1.2, 近 250 交易日 99.5 分位)，换月处断开），
    `Market.jump_days` 接入引擎：可疑跳变当日加入熔断阻断集合（禁止开仓）并写入入池规则 7 的 `data_clean`。
  - 阶梯止损撮合：`StopManager` 收紧后的 `pos.stop`（含 `ladder_stop`）直接用于 `SimBroker.stop_fill`。
- 测试：`tests/test_sim_broker.py` 去掉 xfail，补齐第二代断言并新增 4 项（gap 换算、开盘贴板、2 跳容差、阶梯止损撮合），
  共 16 项；`tests/test_engine.py` 新增 3 项（换月边界换算后成交、盯市状态先于仲裁、跳变日禁止开仓），共 13 项。
  `migration.pending_checks` 清空（移除 owner_task = 3 的 8 项）。
- 复核：pytest 428 passed（guard_run 900 s，68.48 s，exit 0）；check_rules 违规 0 / PENDING 0 / 警告 0；
  verify_progress V1~V23 全 PASS、FAILURES 0。
- 缺陷/设计变更：无新增 D-xx、无 DC；未作废研究判定（当前无研究运行）。本项无回测运行，无 sanity.json。
- 下一步：任务 3 c9（影子账本与恢复路径）、c10（sanity.py 与 metrics 新字段）、c11（真实数据行为检查）。


  `scp` 到 `tokyo:~/backup/`，两侧 SHA256 均为 `5d907084720b256a02f61dd3fbb8c57ffbf0eef6cb39c34d1a89224dc30547be`（22 M）。
  `data/` 为 git 忽略目录，备份文件不入库；新快照 20261203 完成后再做一次同样的异地备份。

## 2026-12-04 早上：S 第 7 步（原始数据快照）核对与提交

- `snapshot` 作业 2026-12-03 20:07:46 启动，**77/77 品种跑完**，`exit_code = 1`（仅因 6 个品种 `partial`）。
- 结果：71 个 `ok` + 6 个 `partial`（JR 失败 20、LR 24、PM 20、RI 24、WH 14、ZC 18，共 120 条），
  120 条失败全部为 `RuntimeError: 等待 K 线超时（25 秒无已结算数据）`，即这些历史合约无成交、无已结算 K 线；
  按 S 第 7 步"如实记录、标为不可用、不阻塞"处理。
- 写入 `data/raw/20261203` 共 **5389 个文件**；清单 `progress/data_manifest/raw_20261203.json` 入库（1.75 MB）。
- **基准 10 品种（c、m、RM、MA、TA、v、bu、rb、FG、SA）1H/1D 全部 `ok`**，满足 S 第 7 步的核对要求。
- ledger：`data.snapshot_dirs` 追加 `data/raw/20261203`；`data.snapshot_end` 保持 20261201（留出集划定基准，永不修改）；
  `setup_steps."7" = done`。第 8 步（留出集）已完成，不重做。

## 2026-12-04 07:23 开场（第三会话）

- 环境：Python 3.11.9 / tqsdk 3.10.6 / status=ready；凭据可用；无运行中的后台作业。
- 自检：pytest **302 passed / 59 xfailed / 23 xpassed**；check_rules 违规 0、PENDING 3（R18）；verify_progress FAILURES 0。
  `last_green_commit` 由 dadcb2e 更新为 6887920（提交 26ed736）。
- A4 备份补齐：`data/backup/raw_20261203.zip`（88.9 MB）已 `scp` 到 `tokyo:~/backup/`，
  两侧 SHA256 均为 `bb894a530dbc3bdc6ed8f8d823a93f2bd5c40dadbab9aedecf46f015fcdd0ecf`。
- 下一步：任务 1 c10（多快照合并 + research_start + 报告折数）。本会话上下文预算已接近上限，按第七节报告后停止，
  未开始 c10（避免中途停止）。

### 2026-12-04 08:00 git push 结果（规则页第五节第 1 条：失败记录后继续，不 force）

- 本机 → GitHub：**失败**。`git push origin develop` 报 `Failed to connect to github.com:443`（约 21 s）；
  `git ls-remote origin` 经 guard_run 40 s 超时（退出码 124）；本机无 `http.proxy`/`https.proxy`/环境代理，github.com 直连不可达。
- 本机 → 东京服务器裸仓库（兜底镜像）：**成功**。新增 remote `tokyo-mirror` = `tokyo:~/backup/future.git`，
  `git push tokyo-mirror develop` 推上 54 个提交（develop = 1e650ed）。
- 东京服务器 → GitHub：**可达但无凭据**。`git ls-remote` 读到 `refs/heads/develop = 33346c8`（本地为 `ANCESTOR`，可快进），
  `git push` 报 `could not read Username for 'https://github.com': terminal prompts disabled`（服务器未配置 credential helper / PAT）。
- 结论：本地未推送成功，未使用任何 force 操作；等本机可访问 GitHub 或服务器配置好凭据后再推，届时为快进推送。









## 2026-12-04 任务1 c10/c11（0-总控调度）

- 开场：环境 ready（Python 3.11.9 / TqSdk 3.10.6）；schema 2、migration.done = true；工作区仅有上一会话遗留的
  未跟踪文件 `_g7.txt` → 提交 `future: 接收未提交改动`（6a8f829）；`git pull --rebase` up to date；
  凭据 TQ_AUTH_USER / TQ_AUTH_PASSWORD 可用（只检测存在性）；无运行中后台作业；北京时间 22:32 不在 K12 运维时段。
  全绿基线：pytest 302 passed / 59 xfailed / 23 xpassed、check_rules 违规 0 / PENDING 3 / 警告 0、verify FAILURES 0；
  `last_green_commit` 更新为 6a8f829。
- 交付（ce15454）：
  - `cta/data/term.py`：`expiry_day`、`local_contracts`、`prev_day_daily`、`next_main(product, day)`
    （到期晚于主力、前一交易日 `close_oi` 最大；并列按到期更晚、再按代码确定性）、`next_main_daily`（次主力日线，真实价格）。
  - `cta/data/roll.py`：换月价差改为 §3.5 第 3 条"d 之前 5 个交易日内两合约都有成交的最近同一根 1H"，
    找不到时回退并计入 `roll_gap_fallback`；新增 `gap_between_detail`、`roll_gap_events`、`roll_gap_stats`。
  - `cta/data/sync.py`：新增 `merge_snapshot`（较新快照为准、新增行数与重叠差异计数）。
  - `scripts/sync_data.py`：`--from-raw` 接受多个快照（按日期升序合并），交易日历/合约元数据/换月表/K 线同样合并；
    报告新增 `merge`、`research`（research_start 与 12 折区间）、`next_main_check` 与每品种
    `start`/`end`/`data_start`/`roll_gap_fallback`；质量门禁拒绝与异常失败分开统计（拒绝按 §3.7 记录且不算运行失败）；
    `--research-end` 默认取 ledger.data.research_end。
  - 测试：`test_term` 新增 5 项、`test_roll` 新增 3 项、`test_store_sync` 新增 1 项（302 → 311 passed）。
- c10：后台作业 `sync_c10b`（exit 0）合并两个快照（5309 个序列 / 5,785,620 行，重叠差异 0、缺口 0），
  质量门禁拒绝 2 项（`DCE.b1901` 快照内 `low = 0.0`）；基准 10 品种 `max_error_ticks = 0.0`、
  `KQ.i@` 相关系数 0.9764–0.9950；`research_start = 20180116`、`research_end = 20260529`、12 折。
  `ledger.data.research_start` 已写入。
- c11：`next_main_check` 随机抽查 10 个（品种, 交易日）全部通过（到期晚于主力且前一日 `close_oi` 最大）。
- 复核：pytest 311 passed / 59 xfailed / 23 xpassed、check_rules 违规 0 / PENDING 3 / 警告 0、verify FAILURES 0；
  无新缺陷、无设计变更、未作废研究判定。
- ledger：tasks."1" 11 项全部 pass、status = done；stage 保持 build，下一项为任务 2（c5~c9 与 59 项测试改写）。
- 本会话上下文预算接近上限，按第七节报告后停止。
- push：`git push origin develop` **成功**（`33346c8..34d8b98`，GitHub 本机直连恢复）；已同步兜底镜像 `tokyo-mirror`。


## 2026-12-05 任务3 c9 影子账本 / c10 sanity（0-总控调度）

- 开场：环境 ready（Python 3.11.9 / TqSdk 3.10.6）；schema 2、migration.done = true；工作区干净；
  凭据可用（只检测存在性）；无运行中后台作业；北京时间 02:58 不在 K12 运维时段。
  全绿基线：pytest 428 passed / check_rules 违规 0 / verify FAILURES 0。
- c9（影子账本，设计 §4.7、§7.1）：新增 `backtest/shadow.py`（与 `SimBroker` 同规则撮合、按 R 记账、
  平仓回写 `AccountGuard.on_shadow_result` 与 `on_trade_result(shadow=True)`）；引擎新增
  `_shadow_signals` / `_shadow_rejections` / `_run_shadow` / `close_remaining`，HALT_NEW、策略暂停、
  WATCH 与被风控拒绝的 ENTRY 均按同一规则进入影子账本。
- c10（sanity 与 metrics，设计 §7.3）：新增 `backtest/sanity.py`（S1~S8，verdict = PASS/WARN/FAIL）；
  `metrics.json` 的 `groups` 增加「折」、`meta` 增加 `flatten_events` / `scale_usage` /
  `is_trades_by_fold` / `penalty_folds`；`walkforward` 记录逐折逐尺度样本内笔数与 fold 标记；
  `run.py` 每次运行写 `sanity.json` 并按预登记文件「预期笔数」计算 S8（`diag` 跳过）。
- 缺陷：D-23（`run.py` 在构造 `KlineStore` 之前使用 `store` → `UnboundLocalError`，已修复并加回归测试）、

## 2026-12-05 任务3 c11 真实数据行为检查（0-总控调度）

- c11 共 5 次运行（均为后台作业，`--round diag --mode wf --scale normal`，哑策略，kind=diagnostic、trials=0）：
  1) `c11_dummy_wf` 失败：`ValueError c 保证金率缺失…DCE.c2205` → D-25；
  2) `c11_dummy_wf2` 成功但 0 笔成交、861 条 `UNIVERSE:EXCLUDED` → 按 Q4 排查，D-26；
  3) `c11_dummy_wf3` 28 笔成交、sanity WARN，但 funnel `TRIGGERED` 恒 0 → D-27；
  4) `c11_dummy_wf4` S7 FAIL（运行期间提交了 584840b，缓存键变化，属 S7 正确行为，不改代码）；
  5) `c11_dummy_wf5` **通过**：`runs/diag/normal-diagnostic-20261205-052947`，sanity WARN（仅 S5）、28 笔成交、
     205 笔影子交易；4 折首笔 TRIGGERED 距折起点均为 0，每月 TRIGGERED 20–47，无冷启动。
- 缺陷（均 CLOSED，复现测试已入库）：
  - D-25：历史合约快照缺 margin/commission → `CostModel` 回退到该品种当前上市合约（提交 f7a9c67）。
  - D-26：`BacktestMarginSource` 只读品种覆盖、无覆盖时恒 nan → 全部品种 EXCLUDED（提交 584840b）。
  - D-27：漏斗 `TRIGGERED` 按状态机计数恒 0 → 改为按仲裁前 ENTRY 信号数（提交 584840b）。
- 新增 `scripts/diag_wf_funnel.py`（只读诊断：每折首笔 TRIGGERED 与月度分布，设计 §7.3 S2/S3）。
- 复核：pytest 448 passed（84.06 s，exit 0）；check_rules 违规 0 / PENDING 0 / 警告 0；verify_progress FAILURES 0。
- ledger：tasks."3" c1~c11 全 pass、status = done；stage 保持 build，下一项为任务 4（策略实现）。
- 本会话上下文预算已接近上限，按第七节报告后停止。

  D-24（覆盖率统计切片触发 R18 误报，改为 `.ge()`）。均 CLOSED，无设计变更，未作废研究判定。
- 复核：pytest 445 passed（guard_run 900s，75.93s，exit 0）；check_rules 违规 0 / PENDING 0 / 警告 0；
  verify_progress V1~V23 全 PASS、FAILURES 0。提交 d435e3f；`last_green_commit` = d435e3f。
- 下一项：任务 3 c11（真实数据行为检查）。后台作业 `c11_dummy_wf`（哑策略 `--round diag --mode wf
  --scale normal`，kind=diagnostic，pid 记录在 state/jobs）已启动，预计 20~40 分钟。
- 本会话上下文预算接近上限，按第七节报告后停止（c11 作业完成后下次会话先 `job.py status`）。



## 2026-12-05 任务4 策略实现（第 1 段会话）

- 开场：check_environment ready（3.11.9 / TqSdk 3.10.6）；凭据可用；无运行中作业；
  pytest 448 → 491 passed、check_rules 0/0/0、verify_progress V1~V23 PASS。
- 任务 4 实现：
  - 引擎：`_products_of` 全池（D-28）、`_contracts_of` 次主力候选（D-29）、`Strategy.on_day_end` 默认钩子（D-30）、
    `StrategyContext.next_trading_day()`、日终 `on_day_end` 调用与 term/regime/adx 的次日生效口径（DC-10）。
  - 策略：A/B/C/D 加 warmed 门与 `initial_atr_mult` 配置化；新增 E（横截面动量）、G（双均线+阶梯）、
    I（期限结构 carry）、K（肯特纳假突破）；`backtest.run` 注册 E/G/I/K 并默认全池。
  - 数据层：`RollMap` 合约序列/有成交行/换月表三级缓存（D-31，全池诊断从不可完成降到可运行）。
  - 测试：新增 test_strategy_e/g/i/k、test_engine_day_end、test_roll 缓存回归；共 491 passed。
  - 提交：`dd5f576`（任务4 开始）、`879c1d3`（引擎/全池/E）、`f066342`（G/I/K 与引擎测试）、
    `661f043`（DC-10 与 c4/c6 复核）、`4e1ac36`（D-31）、`f8015d8`（funnel.json）。
- 任务 4 检查项：c1~c4、c6 pass；c5 真实数据行为检查以后台作业 `t4_diag_all` 运行（A~K 各一次 normal/single 诊断），
  结果待核对后把任务 4 标 done。

## 2026-12-05 任务4 c5 诊断首轮失败排查（D-32）

- 开场：check_environment ready（3.11.9 / TqSdk 3.10.6 / module_path 在 .venv 内）；凭据可用（未联网）；
  后台作业 `t4_diag_all` 已完成（exit 0，但 8 个策略子进程全部 exit 1）；工作区干净；HEAD=20dce0d ≠ last_green_commit=325ffe2，
  故执行完整复核：pytest 491 passed（47.18 s）、check_rules 0/0/0、verify_progress V1~V23 PASS。
- 首轮诊断失败根因：`t4_diag_all.log` 中 8 个策略同一报错 `LR 保证金率缺失且快照无法反算（CZCE.LR205/207）`。
  LR（晚籼稻）有 K 线但全市场快照无 `margin`（77 个品种中唯一），在交易池中被规则 2 判 EXCLUDED，本不该参与；
  但 `BacktestEngine._arbitrate` 对该结算时刻所有有行情的品种计算 `OrderFacts`，因此任何品种的信号都会触发 LR 的成本计算并抛错。
- 缺陷 D-32（OPEN → CLOSED）：修复为"只为本批有信号的品种计算成本"，信号品种自身缺保证金率时按设计 §7.2
  「校验失败的信号与实盘一样被拒绝」记 `REJECT_RISK:missing_margin`（新增 `Portfolio.reject`），不中断运行。
  复现测试：`tests/test_engine.py::test_arbitration_skips_products_without_signal`、
  `tests/test_engine.py::test_entry_signal_without_margin_is_rejected`。提交 `38cf58a`。
- 修复后复核：pytest **493 passed**（guard_run 900 s，44.93 s）；check_rules 违规 0 / PENDING 0 / 警告 0；
  verify_progress V1~V23 全 PASS、FAILURES 0。
- 诊断重跑改为按策略并行（16 逻辑核 / 15.8 GB，离线回测只读数据层，不违反 K16）：作业 `diag_A`、`diag_B`、`diag_C`、`diag_D`
  同时运行，其余策略在有空闲内存时按同样方式启动；`t4_diag_all` 串行脚本已按 PID 终止（避免重复运行）。
- 说明：首轮诊断没有产生 `runs/diag/` 目录，不计入任何轮次、不作废任何研究判定（build 阶段）。
- 下一步：作业完成后读取 `runs/diag/<run>/{sanity.json,funnel.json}`，核对每个策略 sanity 与每月 TRIGGERED，
  通过则 tasks."4" c5 = pass → 任务 4 done；随后进入 research 阶段（研究闸门要求先发 00）。

## 2026-12-05 任务4 c5 诊断第二轮（并行的 run 目录冲突与 sanity 口径）

- D-32 修复后重跑诊断：为避免串行 8×40 分钟，改为按策略起独立后台作业（离线回测只读，不违反 K16）。
  第一份完成的是策略 B（目录 `normal-diagnostic-20261205-101113`），sanity FAIL（S1 WH:23、S3 首信号 842 日/ACTIVE 45）。
- 调查结论：
  - S1 把从未入池的近似无成交品种（WH）计入「有数据但指标无效」→ 与设计 §7.3 S1「已可交易品种」不符（D-33）。
  - 单次运行的折起点取日历首日 20140102（数据最早为 20160215），S3 的「同期 ACTIVE」又取整折最大值（D-34）。
  - 同一秒启动的两次运行写进同一个 `runs/diag/<尺度>-<kind>-<时间戳>` 目录，A 与 B 互相覆盖（D-35）；
    该目录改名 `normal-diagnostic-20261205-101113-COLLIDED` 留档，不参与任何统计。
- 修复与测试：`_coverage_stats` 只统计 ACTIVE 交易日（`_active_days`）；`first_data_day` 作为单次运行折起点；
  S3 只看折起点起 40 个交易日窗口的 ACTIVE；`unique_run_dir` 解决目录冲突。
  新增回归测试 3 个。提交 `3bf2574`。
- 复核：pytest **496 passed**（47.39 s）；check_rules 违规 0 / PENDING 0 / 警告 0；verify_progress V1~V23 PASS、FAILURES 0。
- 观察（不改代码，按 Q4 记录）：策略 B 的诊断 2019-04 起长期 HALT_NEW（S5 WARN 94% guard_halt_new），
  影子账本累计 R 从未转正，属策略无正期望时的保护性停开仓；恢复路径（冷却 + 影子 R > 0）存在。
- 下一步：重跑 8 个策略（作业 `diag2_A`~`diag2_D` 已启动，其余待内存空出后启动），
  逐策略核对 sanity 与每月 TRIGGERED，全部不 FAIL 且 TRIGGERED > 0 时 tasks."4" c5 = pass。





## 2026-12-05 任务4 c5 通过（build 完成 → research）

- 第三轮诊断（作业 `diag3_A`~`diag3_K`，8 个策略并行、各自独占运行目录）：全部 exit 0，sanity 均为 **WARN**（无 FAIL），
  TRIGGERED 全部 > 0：
  A `runs/diag/normal-diagnostic-20261205-113630`（37 笔成交 / TRIGGERED 4788）、
  B `...-113633`（79 / 5356）、C `...-113635`（41 / 6020）、D `...-113637`（9 / 1298）、
  E `...-113639`（28 / 1280）、G `...-113641`（68 / 8210）、I `...-113644`（56 / 2604）、K `...-113646`（56 / 15904）。
  每月 TRIGGERED 明细与各项 sanity 结论写入 `progress/reviews.md`。
- WARN 均来自 S5（单一拒绝原因 > 80%）：A/B/C/G 为 `REJECT_RISK:SYSTEM_STATE:guard_halt_new`（回撤触发的保护性停开仓，
  影子账本仍在交易、S4 PASS），D/E/I/K 为 `IGNORE_OTHER_OWNER`（单策略下同品种持仓期间的反向/重复信号）。
  按 Q4 排查：2016–2018 年的零信号月来自交易池尚未建立（2018-07 起才 ≥ 3 个 ACTIVE），S3 PASS，不是冷启动缺陷。
- 不参与统计的目录：`normal-diagnostic-20261205-101113-COLLIDED`（A/B 同秒覆盖的损坏目录）与
  `normal-diagnostic-20261205-110000`（D-33 修正前的 E 运行，sanity FAIL），两者都只是诊断产物，不进 ledger、不作废任何研究判定。
- ledger：tasks."4".c5 = pass、tasks."4".status = done；tasks 1~4 全部 done 且 migration.pending_checks 为空 → stage = research。
- 提交：`3bf2574`（D-33/34/35）、`0deb504`（D-33 no_universe 口径）、`87fb9ea`（c5 通过、任务4 done、stage=research）、
  `4f1438c`（last_green_commit=87fb9ea）、`68e3e11`（c5 诊断运行产物）。
- 推送：`tokyo-mirror` 成功（4f1438c..68e3e11）；`origin` 两次失败（Connection reset / Empty reply），本会话不再重试，
  下次会话先 `git push origin develop`。


## 2026-12-05（23:02 起）研究轮次准备会话

- 开场检查：环境 ready（3.11.9 / TqSdk 3.10.6）；pytest 516→519→520 passed；check_rules 0/0/0；
  verify_progress V1~V23 全 PASS；git 干净；凭据可用；net_preflight ok；研究闸门初检通过。
- D-53：`scripts/diag_summary.py` 引用不存在的 `pool.core`（趋势年分类无法计算）。
  修复改用 `candidate_products()` + 回归测试 `tests/test_diag_summary.py`；提交 `6b29b6f`、`e6acb01`。
- 新增 `scripts/round_freq.py` + `tests/test_round_freq.py`：按计划 4 第四节口径从诊断运行计算
  研究期前 24 个月月均 TRIGGERED、样本外 72 个月、预期笔数与 ACTIVE 分布。
- 离线计算趋势年/震荡年分类（全候选品种宽度，P15）：`progress/probe/regime_breadth.json`，提交 `d344fed`。
- 诊断作业 diag4_A/diag4_B/diag4_G（normal/single/base，不计试验）同秒启动时写入同一目录，
  A 的结果被 B 覆盖 → **D-54**：`backtest/run.py` 增加 `allocate_run_dir`（原子 mkdir）并加回归测试；
  提交 `6ac5b68`。B 的结果留档 `runs/diag/normal-diagnostic-20261205-230441-Bcopy`；A 改为修复后单独重跑（diag5_A）。
- 因 D-54 改动了 `backtest/run.py`（决策范围），研究闸门失效：ledger.blockers 新增 B-AUDIT（owner=user）。
  R-A 预登记与正式 wf 运行须等使用者重新发送 `00-排查-独立安全审查.txt` 并取得 PASS。
- 机械复核（修复后）：pytest 520 passed；check_rules 违规 0 / PENDING 0 / 警告 0；verify_progress FAILURES 0。
- 下一次：发 `00`；PASS 后发 `0`（从 R-A 预登记开始）。


- diag5_A（修复后单独重跑，normal/single/base）完成：runs/diag/normal-diagnostic-20261205-235801，sanity WARN；研究期前 24 个月 TRIGGERED 合计 908（月均 37.83），样本外 72 个月 → 预期笔数 2724（progress/probe/round_freq_A_20261205.json）。


## 2026-12-06 09:48 研究阶段会话（开场复核 → 研究闸门 → R-A 预登记与运行）

- 开场：环境 ready（3.11.9 / TqSdk 3.10.6）；凭据可用；不在运维时段；无运行中作业；工作区干净（HEAD `9f63371`）。
- 机械复核：pytest **524 passed**（job `pytest_s1`，54.92 s，exit 0）；check_rules 违规 0 / PENDING 0 / 警告 0；
  verify_progress V1~V23 PASS、FAILURES 0 → `last_green_commit = 9f63371`（提交 `f90d366`）。
- 研究闸门：audit 结论 PASS（audit.head `637c081`）且决策范围内 `637c081..HEAD` 无改动 → 通过；关闭 **B-AUDIT**。
- 预登记（单独提交）：R-A `7464149`、R-B `e42c67b`、R-G `d28f9c4`；预期笔数 2724 / 2436 / 3747（仅信号计数）。
  R-A 状态置 in_progress（`3ff567b`）；R-B、R-G 保持 pending，`prereg_commit` 已写入 ledger。
- R-A 正式 wf（`--scale auto --mode wf --cost base`）：首次作业 `r_a_wf`（09:52，超时 4 h）在 72 品种规模下首折 > 30 分钟、
  无法在超时前完成，按 K14 以作业 PID 结束（未产生结果、不计试验、空运行目录已删除）；10:19 以 12 小时超时重启为
  作业 `r_a_wf2`（PID 40160，日志 `logs/jobs/r_a_wf2.log`），本会话结束时仍在运行。
- 下一次：发 `0`；开场先 `job.py status`，`r_a_wf2` 完成后读 `runs/R-A/auto-wf-<时间戳>/sanity.json` 与 `meta.json`，
  再跑压力/极端成本、参数平原、固定全池对照等诊断并判定 R-A，随后按队列处理 R-B、R-G。


## 2026-12-06 17:25 R-A wf 作业中止与 D-59（性能缺陷）

- `r_a_wf2`（10:19 启动，12 h 上限）到 17:15 只完成 5/12 折，每折耗时 57.7 / 67.2 / 89.2 / 95.9 / 105.8 分钟且线性增长，
  外推单轮 wf 约 24 h > 上限 → 按 K14 以 PID 23872 结束；`r_a_wf`（4 h 上限）先前连 1 折未完成也已结束。
  两次运行均无 `metrics.json`/`sanity.json`，**不计试验**（trials_used 仍 27）。
- 根因：每个样本内 run 新建 `Market → RollMap`，`_series_cache` 键含 `end`，12 折 × 3 尺度 = 36 次冷启动，每次重读 72 品种
  全部历史合约并前复权拼接；历史合约数随 `data_end` 增加 → 每折递增（旁证：单次 10 年诊断 `diag5_A` 34.7 分钟）。
- 记录：**D-59 OPEN（owner=ai）**（reviews.md）与 **B-PERF open**（ledger.blockers）。修复触及 `cta/data/roll.py`、`backtest/`
  （决策范围）→ 修好且测试全绿后须重新发 `00` 取得 PASS 才能继续研究运行。
- 产物：`runs/R-A/auto-wf-20261206-095220`（空）已删；`runs/R-A/auto-wf-20261206-101900` 保留 `fold_0..4.json`（void，仅作性能证据）。
- 最新机械复核（本次记录前）：check_rules 违规 0 / PENDING 0 / 警告 0；verify_progress FAILURES 0。


## 2026-12-06 18:20 D-59 修复（wf 准备阶段性能）与复核

- 复现测试 4 个（`test_series_cache_reused_across_ends`、`test_spliced_end_is_slice_of_full_series`、
  `test_roll_gap_events_filtered_by_end`、`test_shared_roll_map_across_runs_reads_contract_once`），
  修复前 3 个失败；修复后 `tests -q` 528 passed / 52.12 s，check_rules 0/0/0，verify_progress FAILURES 0。
- 修复：`RollMap` 原始 K 线按 (合约, 周期) 全量缓存、`end` 只切片；`spliced`/`roll_gap_events` 按
  (品种, 周期, end) 缓存；`run_backtest(roll=)` + `execute_walkforward` 一次 wf 共享一个 `RollMap`；
  `Market.real` / `contract_series` / `_oi_close` 复用 `RollMap.raw_series`。
- 等价性：修复前代码树（`git archive 57a5d48`）与修复后同一探针输出逐键相同（`logs/tmp/d59_*.json`，diff 为空）。
- 性能：77 品种准备 首个 run 198.28 s / 复用共享 RollMap 70.95 s（0 次 CSV 读取）/ 新建 RollMap 197.54 s
  （`logs/tmp/d59_perf.json`）。
- 提交：`662f963`（缓存 + wf 共享 + 测试）、`564b7fb`（派生缓存按 end 键控）。
- 研究闸门：决策范围变更 → 下次必须发 `00-排查-独立安全审查.txt` 取得 PASS 后才能重跑 R-A。
- 推送：`tokyo-mirror` 成功（57a5d48..e02b9d4）；`origin` 首次推送后本地 `origin/develop` 已到 `e02b9d4`，
  随后一次重试 `fatal: unable to connect to server`（网络，未重试）。
- 下一次：发 `00`，PASS 后发 `0`（重跑 R-A wf）。


## 2026-12-06 19:00 研究阶段会话（开场复核 → 研究闸门 → 重启 R-A wf → 任务 5 离线填充）

- 开场：北京时间 18:55–19:10，处于 18:55–19:35 禁网窗口（K12），本会话**未执行任何联网步骤**（net_preflight、git push 均 deferred）。
  环境 `check_environment.py` → ready（3.11.9 / TqSdk 3.10.6，module_path 在 `future/.venv`）；凭据注入当前 shell 成功（不打印值）；
  `job.py status` 无 running 作业；工作区干净（HEAD `7ee6eb7`）。
- 机械复核：`pytest tests -q`（job `open_pytest_1206`，900 s）→ **530 passed**（66.36 s）；
  `check_rules` 0/0/0；`verify_progress` V1~V23 PASS、FAILURES 0 → `last_green_commit = 7ee6eb7`（提交 `0bde1a3`）。
- 研究闸门：`audit.verdict = PASS`（`audit.head = 7460c3e`），`git diff --name-only 7460c3e HEAD` 只含 `progress/` 与
  `runs/diag/audit-20261206-*` → 决策范围为空，闸门通过。
- R-A 正式 wf 重启：作业 `r_a_wf3_1206`（PID 26820，19:03:40 启动，超时 43200 s），
  `runs/R-A/auto-wf-20261206-190342/`；会话结束时仍在运行（尚无 folds 输出）。
- 研究阶段填充工作（4-策略研究 第三节第 8 条 / 0-总控 第三节第 6 条，任务 5 离线部分）：
  - `cta/state.py` + `tests/test_state.py`（18 项）：state.json 原子写与 10 份轮转备份、损坏回退、
    journal.sqlite 8 张表与追加接口、DOWNTIME 事件。提交 `8a1e51d`。
  - `cta/alert.py` + `tests/test_alert.py`（13 项）：脱敏、通道报文、主备切换、指数退避 3 次、10 分钟去重、
    队列 + 独立线程。**D-61**（脱敏正则漏 `TQ_AUTH_PASSWORD`）已修复并回归。提交 `68ebe12`。
  - `cta/control.py` + `scripts/ctl.py` + `tests/test_control.py`（12 项）：控制文件读写与 pause/resume/flatten/status，
    `live` 下 LOCKED 人工复位被拒绝。提交 `c0577d9`。
- 机械复核（填充工作完成后）：`pytest tests -q` → **573 passed**（63.11 s）；`check_rules` 0/0/0；
  `verify_progress` FAILURES 0；`last_green_commit = 68ebe12`。
- 推送：`origin`/`tokyo-mirror` 的 push 因禁网窗口 deferred，下次会话（非 18:55–19:35）开场补做。
- 下一次：发 `0`；开场先 `job.py status r_a_wf3_1206`，完成后读 `runs/R-A/auto-wf-20261206-190342/` 的
  `sanity.json` 与 `meta.json`，再跑 R-A 第 3 步第 2) 项诊断并按设计 §7.5 判定。


## 2026-12-06 19:10–19:55 研究阶段会话（开场复核 → 研究闸门 → R-A wf 仍在跑 → 任务5 订单执行模块）

- 开场（19:14，处于 18:55–19:35 禁网窗口，K12）：未做任何联网步骤（net_preflight、git push、TqSdk 连接均 deferred）。
  环境 `check_environment.py` → ready（3.11.9 / TqSdk 3.10.6，module_path 在 `future/.venv`）；凭据注入本次在禁网窗口内未使用。
- 机械复核：`pytest tests -q` 573 passed（62.06 s）→ `check_rules` 0/0/0 → `verify_progress` FAILURES 0 →
  `last_green_commit = 8477527`（提交 `9b580e5`）。
- 研究闸门：`audit.verdict = PASS`（`audit.head = 7460c3e`，是 HEAD 祖先）；决策范围内 diff 为空
  （`7460c3e..HEAD` 只含 `cta/alert.py`、`cta/control.py`、`cta/state.py` 等工程文件）→ 闸门通过。
- 后台作业：`r_a_wf3_1206`（PID 26820 → 真实回测子进程 50772）19:03:40 启动、12 h 上限，本会话结束时仍在运行，
  `runs/R-A/auto-wf-20261206-190342/` 尚无 fold 输出（首折未完成），日志为空（stdout 缓冲）。不计试验。
- 填充工作（5 号指令第二节离线部分）：交付 `cta/execution.py`（`Executor` 订单状态机 + `RollExecutor` 换月两腿）
  与 `tests/test_execution.py`（24 项，替身 Gateway + 注入时钟）。要点：对手价/tick 取整/夹板、开仓偏离放弃、
  超时先撤单再追价（开仓 3 次后放弃）、`FINISHED` 但 `volume_left > 0` 判未成交、撤单以柜台状态为准、
  SHFE/INE 平今平昨、确定性 order_id 与重启接管、封板不撤单、ORDER_RATE 只计开仓、dry-run 不报单、
  `roll_plan` 两腿与止损平移、风控复核失败/新腿放弃 → `ROLL_ABORT`。
  R12 复核要求 `insert_order`/`cancel_order` 只出现在 `cta/broker/tq.py`，故网关方法命名为 `send_order`/`revoke_order`。
- 机械复核（填充完成后）：`pytest tests -q` **597 passed**（59.90 s）；`check_rules` 0/0/0；`verify_progress` FAILURES 0。
  提交 `247e885`。
- 注：本会话中一次 PowerShell `Set-Content -Encoding UTF8` 回写导致两个文件中文乱码，已整体重写修正（内容不变），
  复核后测试与规则检查均全绿；后续不再用该方式改写 UTF-8 源码。


- 推送（19:50 后已离开禁网窗口）：`origin/develop` 与 `tokyo-mirror/develop` 均为 `d24a612`（`git ls-remote` 核实）。
- 作业观察（19:55）：回测子进程 CPU 约 50 分钟（单核满载），`runs/R-A/auto-wf-20261206-190342/` 仍为空 ——
  `backtest.run` 在数据准备完成后才 `allocate_run_dir`，说明仍在首个样本内回测阶段；作业可续跑（fold 缓存）。
- 下一次：发 `0`；开场先 `job.py status r_a_wf3_1206`，完成（或超时）后读 `runs/R-A/auto-wf-20261206-190342/` 的
  `sanity.json` / `meta.json`，再执行 R-A 第 3 步第 2) 项诊断并按设计 §7.5 判定；作业未完成时继续任务 5 离线填充
  （下一模块：`cta/broker/tq.py` 与 `cta/app.py`）。


## 2026-12-06 20:0x 研究阶段会话（开场复核 → 闸门 → R-A 作业仍在跑 → 任务5 TqSdk 适配层）

- 开场：北京时间 19:56（已过 18:55–19:35 禁网窗口）；`check_environment.py` → ready（3.11.9 / TqSdk 3.10.6，
  module_path 在 `future/.venv`）；凭据可用；`git pull --rebase` Already up to date；工作区干净（HEAD `26889d7`）。
- 机械复核：`pytest tests -q` 597 passed（61.26 s）→ `check_rules` 0/0/0 → `verify_progress` FAILURES 0 →
  `last_green_commit = 26889d7`（提交 `9f04b9f`）。
- 研究闸门：`audit.verdict = PASS`（`audit.head = 7460c3e`）；`git diff --name-only 7460c3e HEAD` 只含
  `cta/alert.py`、`cta/control.py`、`cta/execution.py`、`cta/state.py`、`scripts/ctl.py`、`tests/`、`progress/`、
  `runs/diag/`（工程与诊断）→ 决策范围为空，闸门通过。R-A（in_progress）继续。
- 后台作业：`r_a_wf3_1206`（PID 26820，19:03:40 启动，12 h 上限）仍在运行；`runs/R-A/auto-wf-20261206-190342/`
  仍只有空 `folds/` 目录（首折未完成，stdout 缓冲），不作判定、不计试验。
- 填充工作（5 号指令第二节离线部分）：交付 `cta/broker/tq.py` + `tests/test_tq_broker.py`（19 项）——
  账户构造（K9）、订阅幂等（K2/K3）、`underlying_symbol`（K6）、唯一 `insert_order/cancel_order` 位置（K8）、
  `TradeRecord.trading_day` 注入、TqScenario 限时 180 秒与 `quote.margin` 回退告警（K10、§4.2）。
- 机械复核（填充完成后）：`pytest tests -q` **616 passed**（69.03 s）；`check_rules` 0/0/0；`verify_progress` FAILURES 0。
  `tasks."5".checks.c1` 置 pass；`tasks."5"` 保持 in_progress。
- 量化口径：本模块不涉及回测、数据、指标、策略与风控计算（P1~P34 无影响）。
- 下一次：发 `0`；开场先 `job.py status r_a_wf3_1206`，作业完成后读 `runs/R-A/auto-wf-20261206-190342/` 的
  `sanity.json` / `meta.json`，再按 4 号指令第三节第 3 步第 2) 项做诊断并按设计 §7.5 判定；作业未完成时继续
  任务 5 填充（下一模块：`cta/app.py` 与 `cta/report.py`）。

- 追加填充：`cta/report.py`（日报/周报，设计 §6.4）+ `tests/test_report.py`（4 项）。栏目覆盖权益、净值、峰值净值、
  回撤、当日盈亏、持仓明细（品种/策略/方向/成本/止损/阶段/浮动 R）、当日成交、被拒信号、交易池入池与出池、
  系统健康（断线/最大延迟/内存）；周报做区间、周盈亏、周内最大回撤、成交与被拒合计、入池/出池去重。
- **D-62（CLOSED）**：`cta/report.py` 文档字符串含 `progress/` 字样触发 R7（cta/ 不得引用进度文件）；
  `check_rules` 报 `FAIL R7 cta/report.py:4` → 删除该措辞后 0/0/0。
- 机械复核：`pytest tests -q` **620 passed**（59.19 s）；`check_rules` 0/0/0；`verify_progress` FAILURES 0。
- 下一次：发 `0`；开场先 `job.py status r_a_wf3_1206`；作业完成后读
  `runs/R-A/auto-wf-20261206-190342/` 的 `sanity.json` / `meta.json` 并做诊断与判定；未完成时继续任务 5
  填充（下一模块：`cta/app.py` 与 `scripts/supervise.py`/部署文件核对）。


## 2026-12-06 20:35 研究阶段会话（开场复核 → 闸门 → R-A 作业仍在跑 → 任务5 部署脚本与 Docker 文件）

- 开场：北京时间 20:35:28（已过 18:55–19:35 禁网窗口）；`check_environment.py` → ready（3.11.9 / TqSdk 3.10.6，
  module_path 在 `future/.venv`）；凭据可用；分支 develop，工作区干净（HEAD `78238d8`）。
- 机械复核（HEAD ≠ 上次 last_green，全量跑）：`pytest tests -q` **620 passed**（72.95 s，作业 `open_pytest`，exit 0）
  → `check_rules` 违规 0 / PENDING 0 / 警告 0 → `verify_progress` V1~V23 PASS、FAILURES 0 →
  `last_green_commit = 78238d8`（提交 `820a86b`）。
- 研究闸门：`audit.verdict = PASS`（`audit.head = 7460c3e`）；`git diff --name-only 7460c3e HEAD` 在 `cta/` 下只有
  `alert.py`、`broker/tq.py`、`control.py`、`execution.py`、`report.py`、`state.py`（均不在 `cta.config.FROZEN_FILES`，
  属执行/持久化/告警工程代码），`backtest/`、`config/*.toml`、`scripts/audit.py` 无变更 → 决策范围为空，闸门通过。
- 后台作业：`r_a_wf3_1206`（job PID 26820 → worker PID 50772，19:03:40 启动，12 h 上限）仍在运行：
  worker CPU 累计 5467→5939 s、内存 292→224 MB、`stdout` 仍缓冲（日志 0 字节），run 目录仍只有空 `folds/`，不作判定。
- 填充工作（本轮）：部署侧脚本与容器文件 —— `scripts/healthcheck.py`（心跳 90 秒判定）、
  `scripts/export_journal.py`（sqlite 在线备份一致性快照）、`scripts/supervise.py`（子进程退出 10 秒后拉起、
  `stop.flag` 退出、PID 写 `state/`）、`Dockerfile` / `docker-compose.yml` / `.env.example`（设计 §6.6 逐行落地）
  + `tests/test_deploy.py`（13 项离线用例）。
- 机械复核（本轮完成后）：`pytest tests -q` **633 passed**（70.74 s，作业 `task5_deploy_test`，exit 0）；
  `check_rules` 违规 0 / PENDING 0 / 警告 0；`verify_progress` V1~V23 PASS、FAILURES 0。提交 `34f8991`。
- 下一次：发 `0`；开场先 `job.py status r_a_wf3_1206`，完成（或超时）后读
  `runs/R-A/auto-wf-20261206-190342/` 的 `sanity.json` / `meta.json` 并做诊断与判定；未完成时继续任务 5
  填充（下一模块：`cta/app.py`：`--mode`/`--frozen` 校验、overlay 收紧、`CANDIDATE.json` conditional、主循环与日终调度）。


## 2026-12-06 22:10–23:25 停旧作业 → 修复 D-63/D-64 → 独立审查 PASS

- 停作业：`r_a_wf3_1206`（PID 26820 树）22:12 结束；仅完成 fold_0，未产出 metrics/sanity → 不计试验。
- D-64（性能，CLOSED）：profile 显示一个月/77 品种窗口 `store.load` 被调用 **27,123 次、占 90 s 中 83 s**；
  根因是 `RollMap._series` 缓存上限 64 条 → 缓存抖动。修复：`_series_cache_size=4096`、`_frame_cache_size=512`
  （`cta/data/roll.py`），并把 `_update_universe`/`locked_recent`/`_atr_at`/`_main_at` 改为缓存的 numpy 视图
  （`backtest/engine.py`）。等价性：`tests/test_engine_universe_fastpath.py`（旧 pandas 口径作 oracle）。
- D-63（性能，CLOSED）：`execute_walkforward` 的样本内运行改传
  `history_start = warmup_start(fold.is_start, calendar, 130)`（设计 §7.1 预热 120 日 + 10 日缓冲；样本外不变），
  预热天数计入默认缓存键；测试 `tests/test_walkforward_warmup.py`。
- 效果：1 个月/77 品种 45.2 s → **14.1 s**；24 个月样本内单尺度实测 **223.4 s**（旧代码约 35 min），
  且该折 normal 尺度成交 43 笔与旧跑 `fold_0.json` 的 `normal: 43` 一致 → 全程估算 **3–4 h**。
- 审查（00，独立流程）：`scripts/audit.py --all` 首轮 X7 FAIL（实现把调用方 `cache_key` 二次哈希，契约偏差）
  → 修复 `1811f0c` → 重跑 X1~X10 **全 PASS**（run `audit-20261206-231618`）；A 组：pytest **639 passed**、
  check_rules 0/0/0、verify_progress FAILURES 0；结论 **PASS**，`audit.head = 1811f0c`，
  报告 `progress/audits/AUDIT_20261206_D63_D64.md`。
- 提交：`fa36ddf`（D-63/D-64 修复）、`0a7b711`（审查 A/B）、`1811f0c`（X7 修复）、`af1e96c`（单折实测）、
  `0b52e5d`（审查 PASS）。
- 下一次：发 `0` → 重跑 R-A wf（job.py 用更长 timeout，一次跑完 ~3–4 h；电脑保持开机）。

## 2026-12-06 23:26 研究阶段会话（开场复核 → R-A 正式 wf 启动）

- 开场：北京时间 23:26（不在 K12 的 18:55–19:35 运维窗口）；`check_environment.py` → ready（Python 3.11.9 / TqSdk 3.10.6，
  module_path 在 `future/.venv`）；凭据 TQ_AUTH_USER / TQ_AUTH_PASSWORD 可用（只检测存在性，未打印）。
- git：HEAD `9d4a5d1`，工作区有上一会话遗留的未跟踪产物（`runs/R-A/auto-wf-20261206-190342`、
  `runs/diag/audit-20261206-230521`、`runs/diag/audit-20261206-231618`）→ 原样保留并提交 `07cac31`
  （`future: 接收未提交改动`）；未覆盖、未丢弃。
- 机械复核（HEAD ≠ last_green，按要求全量重跑）：
  `pytest tests -q` **639 passed**（189.84 s，经 `guard_run` 900 s）；`check_rules` 违规 0 / PENDING 0 / 警告 0；
  `verify_progress` V1~V23 全 PASS、FAILURES 0 → `last_green_commit = 07cac31`。
- 假失败排查（非缺陷）：本会话首次用 `job.py` 启动 pytest 时 shell 未设 `PYTHONUTF8/PYTHONIOENCODING`，
  子进程（check_rules / verify_progress）中文输出为 GBK、测试以 utf-8 解码 → 40 failed，全部集中在
  `test_check_rules.py` / `test_verify_progress.py` / `test_net_preflight.py`；按规则页第六节第 1 条重新设置环境后全绿。
  该现象此前已在 `reviews.md`（2026-12-03）记录，本次再次触发，复核记录已补充。
- 研究闸门：`audit.verdict = PASS`（`audit.head = 1811f0c`）；
  `git diff --name-only 1811f0c HEAD` 只有 `progress/` 下 4 个文档（STATUS、审计报告、ledger、log），
  决策范围（`cta.config.FROZEN_FILES` 源码、`backtest/`、`config/*.toml`、`scripts/audit.py`）为空 → 闸门通过。
- R-A 预检：预登记 `progress/rounds/R-A.md`（`7464149`，V5 通过）；`预期笔数：2724` 由
  `backtest.sanity.expected_trades_from_text` 读取核对一致；`classify_kind(wf, base, R-A) = wf`、
  `resolve_trials(wf, auto) = 3`；`trials_used` 27 + 3 = 30 ≤ 100 − 7 = 93，预算满足。
- 启动正式 Walk-Forward（后台作业，规则页第七节）：`r_a_wf_1206d`（2026-12-06 23:36:38，PID 35524，超时 43,200 s），
  run 目录 `runs/R-A/auto-wf-20261206-233639/`；命令
  `.venv/Scripts/python.exe -m backtest.run --round R-A --strategies A --scale auto --mode wf --cost base`。
- 数据抽检（只数覆盖面，不涉及盈亏）：`data/calendar.csv` 覆盖 2014-01-01~2027-01-02；
  `data/adjusted/1h` 77 个品种，最早 20160215、最晚 20261204（磁盘含留出集数据，回测按 `data_end = 20260529`
  切片，越界由 S6 校验）；JR、LR、PM、RI、WH、ZC 六个品种的数据在 20260529 之前结束（流动性差/退市，
  由入池规则剔除，不影响研究窗口）。
- 会话结束状态：wf 仍在运行（按单折实测 223 s 估算全程 3~4 h）；未做任何判定、未增加 `trials_used`、
  未读取留出集。等待期间没有执行 app.py 等大块填充工作（上下文预算留给判定会话）。

## 2026-12-06 23:52 D-65 修复（R-A 首次正式 wf 中止）

- R-A 正式 wf 于 23:36:38 启动（`r_a_wf_1206d`）后，核对 S7 口径发现
  `backtest/run.py` 的期望缓存键缺 D-63 的 `:is_warm=130` 后缀 → 任何 wf 运行的 S7 必然 FAIL。
  已按规则页第五节第 6 条 a) 处理：先复现（`logs/tmp/repro_d65_out.txt`，`match = False`），
  再写测试 `tests/test_fold_cache_key.py`，再修复（`backtest/walkforward.py::fold_cache_key`、
  `backtest/run.py::collect_fold_cache`）。
- 中止的 wf（PID 35524 进程树，K14）无 `metrics.json`/`sanity.json`，不计试验，`trials_used` 仍 27。
- 本次修复触及决策范围（`backtest/`）→ 研究闸门要求重新发 `00` 取得 PASS 后才能重跑 R-A。
- 运维要求：wf 运行期间不得提交（缓存键含提交号，设计 §7.10 P12）。

## 2026-12-07 07:12 00-排查 独立安全审查（D-65 后重审）

- 指令：`plan/00-排查-独立安全审查.txt`；HEAD 起 `533551f`，结论提交前 `a484c91`；stage=research，trials_used=27/100。
- 机械项：A1 ready/3.11.9/3.10.6（module_path 在 future/.venv）；A2 首轮因 D-66 超时，修复后
  `audit1207_pytest2` → **643 passed**（117.93 s，0 failed/xfail）；A3 check_rules 0/0/0、verify_progress V1~V23 PASS；
  A4 `scripts/audit.py --all` → `runs/diag/audit-20261207-073957`（419.8 s，X1~X10 全 PASS）。
- 新发现并修复（提交 `a484c91`）：D-66 预热测试超时（去掉无用的 `engine.run()`，新增窗口守卫测试）；
  D-67 audit X7 未覆盖同目录缓存复用 + X2 用根数下标（已改为同目录与交易日计数）；
  D-68 样本内 WF 有界预热窗口与 §7.1 原文不一致 → 设计变更 DC-12（§7.1 写明窗口与 +10 日约束）。
- 结论：**PASS**；`ledger.audit.head = a484c91`；`B-AUDIT-D65` 关闭（研究闸门恢复）。
  未作废运行、未改回任何轮次（当前 rounds 无 run）。详细报告：`progress/audits/AUDIT_20261207.md`。
- git：修复提交 `a484c91`；结论提交 `future: 审查 2026-12-07 PASS`（仅 progress/ 与审查产物）。


## 2026-12-07 20:06 研究阶段开场复核（R-A 重跑前）

- 开场：北京时间 20:03（不在 K12 运维窗口 18:55–19:35）；`check_environment.py` → ready
  （Python 3.11.9 / TqSdk 3.10.6，module_path 在 `future/.venv`）；凭据可用（未打印值）。
- git：HEAD `2559b0c`，工作区干净，`origin/develop` 同步；无 remote 拉取需要（已最新）。
- 后台作业：`job.py status` 全部历史作业已结束（无 running）；`r_a_wf_1206d` 为失败（D-65 期间按 K14 结束，
  无 metrics/sanity，不计试验）。
- 机械复核（HEAD ≠ last_green → 全量）：`check_pytest_1207` → **643 passed**（111.47 s）；
  `check_rules` 0/0/0；`verify_progress` V1~V23 PASS、FAILURES 0 → `last_green_commit = 2559b0c`。
- 研究闸门：`audit.verdict = PASS`（`audit.head = a484c91`），`git diff --name-only a484c91 HEAD`
  仅 progress/ 与 diag 报告 → 决策范围为空 → 通过。
- 下一步：按 4 号指令第四节重跑 R-A 正式 wf（`--scale auto`，trials += 3），运行期间不提交。

## 2026-12-08 02:05 研究阶段会话（开场复核 → 接收 r_a_wf_1207 结果 → 作废 D-69 → DC-13）

- 开场：北京时间 01:33:40（不在 K12 的 18:55–19:35 运维窗口）；`check_environment.py` → ready（Python 3.11.9 /
  TqSdk 3.10.6，module_path 在 `future/.venv`）；凭据可用（只检测存在性，未打印）。工作区只有上一会话遗留的
  未跟踪产物 `runs/R-A/auto-wf-20261207-200839/` → 原样提交 `future: 接收未提交改动（r_a_wf_1207 作业输出）`（`5bed6a8`）。
- 后台作业：`r_a_wf_1207` 已 done（exit 0，12-07 20:08:38 → 12-08 00:09:47）；接收 R-A 正式 wf 结果。
- 结果：`runs/R-A/auto-wf-20261207-200839`，`--scale auto`（trials 3，`trials_used` 27 → 30），`selected_scale = normal`；
  `sanity.json` = **FAIL**，唯一 FAIL 项 S3「折6:首信号+49日/ACTIVE 26」；S8 WARN（11 / 2724 = 0.00）、
  S5 WARN（`guard_halt_new` 88%）。⇒ 运行按 Q3 作废（`void = D-69`），不得据此判定 R-A。
- 缺陷与设计变更：**D-69（CLOSED）/ DC-13**——S3 的冷启动口径改为「样本外首笔 TRIGGERED 距 `trade_start`」
  （逐折首笔距离降为报告指标），并新增「整折零信号而其他折正常」的 FAIL 条件；
  `backtest/sanity.py` 与 `design/05-backtest-rollout.md` §7.3 同步，`tests/test_sanity.py` 新增 4 项回归。
- Q4 排查：HALT_NEW 自 2020-06-17 起 1414 个交易日未恢复（影子累计 R 未转正，属保护性停开仓）+ 逐折 9/12 为
  conservative 尺度 → 完整原因见 `progress/rounds/R-A.md` §10，未发现数据/引擎/状态机缺陷。
- 机械复核：`pytest tests -q` **647 passed**（140.86 s，job `checks_1208c`，UTF-8 环境；首次未带 UTF-8 的
  `checks_1208` 出现 40 failed 属已知环境假失败）；`check_rules` 0/0/0；`verify_progress` V1~V23 PASS、FAILURES 0。
- 研究闸门：`backtest/sanity.py` 属决策范围 → 闸门失效，登记 blocker `B-AUDIT-D69`（owner=user）；
  需重新发送 `00-排查-独立安全审查.txt` 取得 PASS 后再重跑 R-A。
- 本次提交：`5bed6a8`（接收改动）、`14b19ab`（D-69/DC-13 修复与 ledger/reviews/rounds/STATUS 更新）、
  `44b80ea`（last_green_commit 14b19ab）。
- push：`origin`（GitHub）失败——`Recv failure: Connection was reset`（网络问题，未重试超过 2 次，未 force）；
  `tokyo-mirror` 成功（`9d4a5d1..44b80ea develop -> develop`）。下次会话开场复核时再试 `origin`。



## 2026-12-09 19:12 研究阶段会话（开场复核 → R-A 判定 failed）

- 开场：北京时间 19:12，处于 K12 运维窗口（18:55–19:35）；`check_environment.py` → ready（3.11.9 / 3.10.6）；
  凭据可用（未打印）。工作区的 11 个未跟踪诊断目录原样提交 `d161a6a`（接收未提交改动）。
- 机械复核：`pytest tests -q` **648 passed**（126.42 s，job `checks_1209`）；`check_rules` 0/0/0；
  `verify_progress` V1~V23 PASS、FAILURES 0 → `last_green_commit = d161a6a`（提交 `777a88a`）。
- 研究闸门：`audit.head = 69de379`，决策范围 `69de379..HEAD` 为空 → 通过。
- 诊断：`scripts/diag_summary.py` 汇总 11 个 selected 尺度诊断（压力/极端/固定全池/8 个扰动）→
  `progress/probe/R-A_diag_20261209.json`；参数平原 4.90%、跨品种 0/8、趋势年回撤 13.02%、震荡年 0.00%。
- 判定：R-A **failed**（压力 PF 0.029、盈亏比 0.329、胜率 18.18%、笔数 11，全部低于 §7.5 趋势类门槛）；
  不设变体。记录写入 `progress/rounds/R-A.md` §12 与 `progress/reviews.md`。
- 下一步：按第四节处理 R-B（预登记 `e42c67b`，预期笔数 2436），试验预算 33 + 3 = 36 ≤ 93。


## 2026-12-10 07:12 研究阶段会话（R-B 正式 wf 接收 → Q4 发现 D-72 → DC-14 修复）

- 开场：北京时间 07:12（不在 K12 运维窗口）；`check_environment.py` → ready（3.11.9 / 3.10.6）；
  凭据可用（未打印）；工作区仅有上一会话遗留的 `runs/R-B/auto-wf-20261209-192656/` → 原样提交 `f6ddda3`。
- 机械复核基线：`pytest tests -q` **648 passed**（job `checks_1210b`；首次 `checks_1210` 未带 UTF-8 出现 40 个已知编码假失败）；
  `check_rules` 0/0/0；`verify_progress` V1~V23 PASS。
- 研究闸门（`69de379..HEAD` 决策范围为空）通过 → 接收 R-B 正式 wf（`r_b_wf_1209`，exit 0）：
  `trials += 3`（33 → 36）、`selected_scale = aggressive`、sanity WARN（S5 98%、S8 12/2436），提交 `074504f`。
- Q4 排查（S8 = 0.00）：2020-08-07 策略 B 连续 6 笔亏损暂停、CAUTION 持续 1311 个交易日；影子账本 940 笔中
  867 笔 `SHADOW_STOP`、均值 -1.009R、暂停后累计 R 从未 > 0 → **D-72**（影子账本只按初始止损平仓，
  HALT_NEW/策略暂停的恢复条件结构性不可达，违反 Q5、§7.10 P2/P4）。
- 修复与设计变更：**DC-14**（影子仓位止损按 §4.6 与真实持仓同一状态机管理）；`cta/stops.py::on_shadow_fill`、
  `backtest/shadow.py` 独立 StopManager + 逐根止损更新、`backtest/engine.py` 传入 `atr_now`/`t_bars`/`next_trading_day`
  与信号的 `risk_period`/`scale`/`ladder_step`；新增 2 个回归测试。提交 `f4bade0`，D-72 CLOSED。
- 修复后复核：`pytest tests -q` **650 passed**（job `checks_1210c`）；`check_rules` 0/0/0；`verify_progress` V1~V23 PASS。
- 影响：R-B 运行作废（`void = D-72`，不作判定）；R-A 判定作废、状态改回 pending（`runs/R-A/auto-wf-20261208-190439`
  标 `void = D-72`）；`trials_used` 保持 36。研究闸门过期，登记 `B-AUDIT-D72`（owner=user）。
- 下一步：使用者发 `00-排查-独立安全审查.txt` 取得 PASS，然后发 `0` 重跑 R-A、R-B。


## 2026-12-10 22:35 研究阶段会话（开场复核 + 研究闸门判定 + 任务5 对照表）

- 开场：北京时间 22:35（不在 K12 运维窗口）；`check_environment.py` → ready（Python 3.11.9 / tqsdk 3.10.6）；
  凭据可用（未打印）；git 工作区干净、`pull --rebase` 已最新；无运行中的后台作业。
- 机械复核基线：`pytest tests -q` **650 passed**（132.30 s，job `pytest_green_1210`）；
  `check_rules.py` 违规 0 / PENDING 0 / 警告 0；`verify_progress.py` V1~V23 全 PASS（FAILURES 0）。
  `last_green_commit` f4bade0 → **af64b0f**。
- 研究闸门：`audit.verdict = PASS`（`audit.head = 69de379`），但 `git diff --name-only 69de379 HEAD` 在决策范围内非空：
  `backtest/engine.py`、`backtest/shadow.py`、`cta/stops.py`（D-72 / DC-14）→ **闸门过期**，本会话不执行任何研究轮次；
  `B-AUDIT-D72`（owner=user）保持 open。
- 填充工作（5 号指令第二节离线部分）：完整读 5 号指令与设计 §6.1–§6.8，盘点 `cta/` 与 `tests/` 现状，
  在 `progress/reviews.md` 建立「任务5 对照表」：§6.1 订单状态机、§6.2 换月规则与两腿执行、§6.3 存储/备份/流水/控制文件、
  §6.6 配置层（冻结校验与 overlay 收紧）已实现且有测试；缺口集中在 **app 层**（`cta/app.py` 仍为空壳，192 字节）——
  §6.5 调度表、§6.6 启动参数、§6.3 启动恢复 2–5（对账与离线回放）、c4 `test_replay_parity`、c5 `test_app_clock`。
  `tasks."5".checks` 保持 c1 pass / c2~c5 pending。
- 下一步：使用者发 `00-排查-独立安全审查.txt` 取得 PASS；随后发 `0` 重跑 R-A、R-B（各 trials +3）。
  等待审查期间继续任务5 剩余工作：`cta/app.py` → `tests/test_app_args.py` → `tests/test_app_clock.py` → `test_replay_parity`/`test_roll_live`。


## 2026-12-11 07:09 研究阶段会话（R-A 重跑接收 → D-75 → 修复 → 请先发 00）

- 开场：北京时间 07:09（不在 K12 运维窗口）；`check_environment.py` → ready（Python 3.11.9 / tqsdk 3.10.6，
  module_path 在 `future/.venv`）；凭据可用（未打印）；git 工作区只有上一会话作业输出，提交 `1b53795`
  （`future: 接收未提交改动`）；`git pull --rebase` 失败（GitHub Empty reply），按第五节第 1 条记录后不再 pull。
- 后台作业：`r_a_wf_1211` done、exit 0（01:00:45 启动、04:56 完成）；接收 R-A 重跑
  `runs/R-A/auto-wf-20261211-010046`（trials_used 36 → 39；sanity WARN，S8 66/2724）。
- 机械复核：带 UTF-8 的 `pytest tests -q` **652 passed**（修复前）；`check_rules` 0/0/0；`verify_progress` V1~V23 PASS。
- Q4 排查（S8 = 0.02）：CAUTION 2020-03-09（dd 8.76%）→ HALT_NEW 2020-06-17（13.33%）→ 恢复 CAUTION 2020-06-24
  → FLATTEN 2023-09-13（18.28%），此后 557 个交易日无成交；TRIGGERED 合计 12,705。
  发现 **D-75**：`BacktestEngine._mark` 从未调用 `guard.on_flat_done()`，LOCKED 与 `bt_lock_days` 模拟复位不可达
  （违反设计 §4.7、Q5）。复现测试 `tests/test_engine.py::test_flatten_reaches_locked_and_sim_reset_allows_new_entries`
  （修复前 `flatten_events == []`）；修复 `backtest/engine.py` 后该测试与 `test_guard.py` 17 passed，全量 **653 passed**；
  `check_rules` 0/0/0；`verify_progress` FAILURES 0。提交 `9e3e1b6`，D-75 CLOSED。
- 影响：R-A 重跑标 `void = "D-75"`（仍计 3 次试验），R-A 改回 `pending`（`trials = 9`，`trials_used = 39`）；
  基于该作废运行启动的诊断批处理已按 K14 按 PID 停止，输出目录未入账。
- 研究闸门：`audit.head = 54acfa7` 的 PASS 因决策范围变化过期；登记 `B-AUDIT-D75`（owner=user）。
  `last_green_commit` → `9e3e1b6`；STATUS.md 已更新。
- 下一步：使用者发 `00-排查-独立安全审查.txt` 取得 PASS；随后发 `0` 重跑 R-A、R-B（各 trials +3）。


## 2026-12-11 21:10 研究阶段会话（开场复核 → R-A 第三次重跑启动，等作业）

- 开场：北京时间 20:51（不在 K12 的 18:55–19:35 运维窗口）；`check_environment.py` → ready
  （Python 3.11.9 / TqSdk 3.10.6，module_path 在 `future/.venv`）；`job.py status` 无运行中作业；
  git 工作区干净、`git pull --rebase` → develop 已是最新（HEAD `dfde746`）。
- 机械复核（HEAD ≠ last_green_commit，全量重跑）：`pytest tests -q` **656 passed**（124.94 s，经 `guard_run` 900 s）；
  `check_rules` 违规 0 / PENDING 0 / 警告 0；`verify_progress` V1~V23 全 PASS、FAILURES 0。
  `last_green_commit` 9e3e1b6 → `dfde746`，提交 `fd55a11`。
- 研究闸门：`audit.verdict = PASS`（`audit.head = 818693e`）；`git diff --name-only 818693e HEAD` 在决策范围内为空
  （其后提交只改 `progress/`）→ 闸门有效。
- R-A：ledger 置 `in_progress`（提交 `260ce9c`），按第四节第 3 步启动后台作业 `r_a_wf_1211c`
  （pid 20804，2026-12-11 20:55:32 启动，timeout 21600，命令 `-m backtest.run --round R-A --strategies A
  --scale auto --mode wf --cost base`），运行目录 `runs/R-A/auto-wf-20261211-205533`（`folds/` 已建，CPU 持续增长）。
  运行完成后 `trials += 3`（`trials_used` 39 → 42）。
- 等待期间（可做项）：`net_preflight` → ok（凭据 TQ_AUTH_USER/TQ_AUTH_PASSWORD 可用，未打印值）；
  TqBacktest 交叉验证作业 `xval_ra_1211` done、exit 0（FG/SA/MA、12 个月），`signal_match = 0.9945`
  （FG 0.9861、SA 1.0、MA 1.0），落档 `progress/probe/verify_tq_R-A_20261211.json`；
  诊断批处理脚本 `logs/tmp/diag_ra_batch_2055.py`（压力/极端成本、固定全池、参数平原 4 参数 ×±20%，共 11 个诊断运行）已备好。
- 约束：wf 运行期间不提交（设计 §7.10 P12，缓存键含提交号），故本段日志、xval 落档与运行输出留待作业完成后一并提交。
- 下一次：先 `job.py status`（期望 `r_a_wf_1211c` done），然后读 `sanity.json`/`metrics.json` → 更新 ledger（runs/trials）→
  运行诊断批处理 → 按第四节第 4 步判定 R-A；随后按 batch 顺序重跑 R-B。

