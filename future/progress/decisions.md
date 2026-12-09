# 决策与设计变更记录（只追加）

## 历史实测（待第 6 步复测确认）

以下条目摘录自旧文件 `docs/research/SETUP_DONE.md`、`docs/research/progress_setup.md`，只保留关于 TqSdk 行为的实测事实，不含任何旧策略、旧研究结论与旧参数。旧文件已在留档提交中保存，随后被删除。

1. 日线的 `datetime` 是**交易日当天 00:00**（实测 `2026-11-20 00:00:00`，周五），同一根日线已包含前一自然日 21:00 起的夜盘。来源：旧实测，未复测。
2. 已下市合约的 K 线序列左端存在 `datetime == 0`（显示为 `1970-01-01 08:00:00`）的占位行，入库前必须过滤，否则价格序列与收益率被污染。来源：旧实测，未复测。
3. 无成交的交易日仍然返回整行：`close = NaN`、`volume = 0`、`close_oi` 有值（TA601 的 300 根里 47 行、MA506 有 65 行），不是缺行。来源：旧实测，未复测。
4. `get_kline_serial` 的序列长度上限实测为 10000 根（请求 20000 实际返回 10000），SDK 源码上限 10000，文档的 8000 偏旧；本项目仍按规则页 K2 取 8000。来源：旧实测，未复测。
5. `query_his_cont_quotes` 的 n 取 200 / 500 / 1000 / 2000 全部成功；n=2000 时 `KQ.m@SHFE.rb` 首日为 2018-08-28，说明主连数据覆盖范围早于已下市合约列表的覆盖范围。来源：旧实测，未复测。
6. `query_quotes(expired=True)` 返回的合约列表被截断：按品种拉取时 CZCE 品种能回溯到 2017-09，而 SHFE/DCE 品种只到 2019-09~2019-12，但同一批 SHFE/DCE 老合约（`DCE.m1801`、`SHFE.rb1801`）的日线实际是取得到的；补齐历史必须按"品种 + 年月"规则生成合约代码后逐个请求，不能依赖合约列表。来源：旧实测，未复测。
7. 早期合约（`DCE.m1501`、`SHFE.rb1501`）3 次重试均为 `TqTimeoutError`（不是"合约不存在"），无法仅凭该结果判定有无数据。来源：旧实测，未复测。
8. `get_trading_calendar` 的可处理范围为 2003-01-01 ~ 2027-12-31（超出抛错"可以处理的范围为…"）；返回字段只有 `date`（datetime64）与 `trading`（bool），没有 `has_night`。来源：旧实测，未复测。
9. `query_symbol_info` 返回包含 `expire_datetime`、`volume_multiple`、`price_tick`、`trading_time_night`、`trading_time_day` 等字段（实测 11 个所需字段全部存在）。来源：旧实测，未复测。
10. `quote.margin` 是**每手保证金金额**而非比率（实测 m 2173.5、rb 2152.5、TA 2321.9、MA 2406.6、c 1516.2）。来源：旧实测，未复测。
11. `quote.commission` 的计量口径按品种混用：m 1.5、c 1.2、TA 3.0 为元/手，rb 0.3075、MA 3.438 为成交额比例口径，因此费率表必须带 `fee_type`。来源：旧实测，未复测。
12. 在市合约数量实测 946、已下市合约数量实测 4742（需 `expired=False/True` 两次查询拼接）。来源：旧实测，未复测。
13. `TqBacktest` 在免费版是否可用，旧实测未执行、未得出结论。来源：旧实测，未复测。

## 第 6 步复测（2026-12-01，probe/probe_20261201.json）

| 旧条目 | 复测结论 |
| --- | --- |
| 1 日线 datetime 为交易日 00:00 | 已复测确认（P2：10 个核心品种 `all_beijing_midnight = true`） |
| 2 `datetime == 0` 填充行 | 已复测确认（P1/P5 过滤后 settled 行数小于序列长度） |
| 3 无成交行 `close = NaN` | 已复测确认（P5 具体合约 8000 行中 settled 约 1,700 行） |
| 5 `query_his_cont_quotes` n=2000 | 已复测确认；`n=2000` 完整返回 2000 行，最早 2018-08-31（旧值 2018-08-28 为 rb 单品种） |
| 9 `query_symbol_info` 字段 | 已复测确认（35 列，含 `expire_datetime`、`price_tick`、`volume_multiple`、`trading_time_day/night`） |
| 10 `quote.margin` 为每手金额 | 已复测确认（具体合约 rb 2148.3、c 1512.7），但主连 `KQ.m@` 为 None，见 DC-01 |
| 11 `quote.commission` 口径混用 | 已复测确认（c 1.2、MA 3.179、rb 0.3071），费率表仍按 `fee_type` 区分 |
| 13 `TqBacktest` 免费版可用性 | 已复测确认：可用（P8 在最近 3 个交易日回测至 `BacktestFinished`） |
| 4、6、7、8、12 | 本次未复测，仍按"未复测"保留 |

### DC-01 主连 quote 的 margin / commission / expire_datetime 为空

- 问题：设计 §3.1 与规则页 K10 表述 `quote.margin` 为每手保证金；实测主连 `KQ.m@` 的 `margin`、`commission` 均为 None，
  `expire_datetime` 为 nan，`open_min_limit_order_volume` 为 0。
- 证据：`progress/probe/probe_20261201.json` P3（17 个品种主连全部 margin=None；具体合约 rb2701 margin=2148.3、commission=0.3071）。
- 改法：主连只用于价格序列与换月映射；保证金、手续费、最小开仓手数、到期日一律取 `underlying_symbol` 具体合约的 quote / `query_symbol_info`。
- 影响：`01-data.md` §3.1 接口口径、`02-risk.md` §4.3 MarginSource 回退行。

### DC-02 CZCE 三位合约代码十年歧义

- 问题：CZCE 合约代码不含年代（如 `RM601`），`get_kline_serial` 返回的序列会混入 10 年前同名合约的 K 线。
- 证据：`CZCE.RM601`（expire 2026-01-16）已结算 1766 根，其中 2016 年 77 根、2025 年 1621 根、2026 年 68 根；
  `CZCE.MA605` 2016 年 676 根；`DCE.c2605` 无此问题。`query_symbol_info` 无上市日字段，只能以 `expire_datetime` 为锚。
- 改法：具体合约 K 线一律按 `(expire_datetime − 900 天, expire_datetime]` 截取，§3.7 增加"合约区间"校验拒绝区间外的行。
- 影响：`01-data.md` §3.1、§3.2、§3.7；`scripts/snapshot_raw.py` 的实现。

### DC-03 `get_trading_status` 实测可用但本项目仍禁用

- 证据：P7 返回 `{'symbol': 'DCE.c2701', 'trade_status': 'NOTRADING'}`，无权限错误。
- 改法：`01-data.md` §3.1 的禁止理由由"需付费权限"改为"本项目不使用"；规则页 K1 的禁用不变，代码中不依赖该接口。
- 影响：`01-data.md` §3.1。

### DC-04 1H 槽位与换月表覆盖范围

- 证据：P1：主连 1H 8000 根覆盖 2022-03-03 至 2026-12-01，槽位 09/10/11/13/14/21/22 共 7 个，
  其中 11:00 槽位实际跨度 120 分钟（含 11:30–13:30 休市）。P4：`n=2000` 完整返回，最早 2018-08-31。
- 改法：§3.2 的"8000 根约覆盖 5 年、每日约 6 根"改为实测值；§3.5 写明 `n` 上限与最早日期。
- 影响：`01-data.md` §3.2、§3.5。

### DC-05 TqScenario 增量保证金等于具体合约 quote.margin

- 证据：P9 十个核心品种的 `scenario_delta` 与 `quote_margin` 完全相等（如 rb 2148.3、bu 5240.4）。
- 改法：无需改接口；确认 §4.3 回退口径可用，账户专属保证金率仍以 `TqScenario(account=当前账户)` 为准。
- 影响：`02-risk.md` §4.3（说明性）。

### DC-06 两个 TqApi 会话可同时在线

- 证据：P10：会话 A 取到 1H 数据后建立会话 B，B 收到 `quote.datetime = 2026-12-01 14:59:59.764004`，
  A 在 B 在线期间仍完成新请求（`get_trading_calendar` 返回 6 行）。非交易时段无业务更新，故以"新请求成功"作为在线判据。
- 改法：§3.4 的"未验证前，回填只在实盘进程停止时运行"改为"实测可同时在线；仍按串行礼仪取数"。
- 影响：`01-data.md` §3.4。

### DC-07 `config/costs.toml` 以行情实测值占位（使用者授权，尚无期货账户）

- 背景：使用者尚未开立期货账户，无法提供期货公司实际费率（B-FEE）。使用者明确授权先按"普遍标准值"填写，以便推进 build/research。
- 取值来源（可溯源）：`progress/probe/probe_20261201.json` P3 的具体合约 `quote`，2026-12-01 实测。
  - 手续费 `open_fee = close_fee = close_today_fee = quote.commission`（元/手，实测值 1.0–3.2）；
  - 保证金率 `broker_margin_rate = quote.margin / (pre_settlement × volume_multiple)`，四舍五入 2 位（实测 0.06–0.16）；
  - `fee_type` 全部为 `per_lot`；`fee_markup` / `margin_markup` 保持 1.0。
- 已知偏差（写清楚，不掩盖）：① 期货公司实收保证金率通常比交易所口径高 2–5 个百分点；② 手续费按手收取的品种实收常见加收 0.5–2 元/手；
  ③ `rb`/`fu` 的实测 commission（0.31/0.40 元/手）明显低于公开的 1‱ 口径，可能低 3 元左右/手，对单手成本影响 < 0.02%，相对 1 跳滑点（10 元）可忽略。
- 处理：B-FEE 保持 **open**（owner=user）；R-P 冻结候选前必须用账户实际费率替换本文件；替换后重跑成本压力/极端情景。
- 影响：`config/costs.toml`；不改设计文档与不可变约束。

### DC-08 复权信号序列改由具体合约 1H 拼接（KQ.m 不作价格来源）

- 问题：设计原文以主连 `KQ.m@` 的 1H 作为复权序列价格来源，并要求逐行校验 `复权价 − adj == 具体合约真实价`
  （误差 ≤ 0.5 跳）。实测该等式无法成立：同一 `datetime` 的 `KQ.m` 与具体合约 1H 收盘价在 2022–2026 数据中
  约 10%~25% 的行相差 1–2 跳（成交量/持仓量也略有差异），另有 `KQ.m` 无成交行（`volume = 0`）带陈旧收盘价，
  例如 2023-04-10 09:00 前后 TA `KQ.m` close=6260 而 `TA309` close=5906；换月日附近还有 `KQ.m` 已切换新合约
  而换月表仍记旧合约的 1 天偏差（bu 20260923、MA 20260924/20260928、eg 20260924/20260928、c 20261015、
  RM 20260930），单行误差最大 661 跳。结果：`sync_data.py --from-raw` 首次运行 17/17 品种 `max_error_ticks`
  为 2–661，与 §3.5 第 7 条门禁（≤ 0.5 跳）冲突，无法进入回测。
- 证据：`data/meta/report_20261201.json`（改造前 `adjusted` 段，`max_error_ticks` 2–661、`watch_products` 17 个）；
  逐行比对见 `logs/diag_all.py` / `logs/diag_big.py` / `logs/diag_roll.py` 的输出（2022–2025 段内 ±1~2 跳差异、
  20230410 的 `KQ.m` 零成交陈旧价、换月日 `KQ.m` 领先换月表一天）。
- 改法：信号序列的价格一律取**具体合约 1H**，按换月表逐交易日拼接（`RollMap.spliced`），再按 §3.5 第 2、3 条
  加法前复权（`RollMap.adjusted`）；`volume == 0` 的具体合约行不进信号序列并计入数据报告；`KQ.m` 只保留
  「换月表来源 + 实时主连 + 复权校验基准」三种用途，换月表与 `KQ.m` 拼接日的偏差写入数据报告
  `roll_alignment_mismatch`，不改变拼接规则。门禁本身不放松（仍为 ≤ 0.5 跳，实测恒为 0）。
- 影响：`01-data.md` §3.2（主连/具体合约用途）、§3.5 第 2、4、5、6、10 条、§3.9（`RollMap.spliced`）；
  `04-live-ops.md` §6.2 换月说明；`00-overview.md` §2.6 `RollEvent` 注释。不可变约束（第四节 C1–C8）不受影响。

### DC-09 `StrategyContext` 增加 `price_tick(product)`

- 问题：设计 §4.6 要求 `stop_dist` 向上取整到跳，`base.size_stop_dist` 需要最小变动价位；但 §2.6 的
  `StrategyContext` 没有提供该字段，策略只能读 `data/contracts.json`（越过只读上下文的边界），
  或放弃取整（与 §4.6 不符）。
- 证据：`cta/stops.py::clip_stop_distance` 需要 `price_tick`；`backtest/engine.py` 的 `Market.spec()` 已持有
  具体合约的 `price_tick`（来自 `data/contracts.json`），只是未暴露给策略。
- 改法：`StrategyContext` 增加 `price_tick(product) -> float`（当前结算时刻所交易具体合约的最小变动价位）；
  回测由 `BacktestEngine.price_tick_value` 实现（按信号帧 `contract` 取 `Market.spec`），实盘上下文在任务 5 实现。

## 第 6 步补测（2026-12-03，第二代全市场口径）

`progress/probe/probe_20261203.json`：P1~P11 全部 `ok`（P3 首次 120 秒超时后改为批量订阅，二次通过；
P1 71.5s、P2 61.8s、P4 5.8s、P5 223.2s、P6 6.6s、P7 10.7s、P8 9.5s、P9 57.5s、P10 51.6s、P11 5.5s）。

| 项 | 实测结论 |
| --- | --- |
| P1 | 基准 10 品种主连 1H 均 8000 根已结算；首根 2022-03-07 09:00，末根 2026-12-03 14:00（北京时间） |
| P2 | 基准 10 品种主连 1D 均 8000 根；首日 2016-01-05（SA 自 2019-12-06），末日 2026-12-03；`all_beijing_midnight = true` |
| P3 | 17 个已配置品种主连 `underlying_symbol` 全部非空，`missing_underlying = []` |
| P4 | `query_his_cont_quotes` 的 `n = 2000` 完整返回 |
| P5 | 基准品种最近 4 个已下市主力合约 1H 可取，`query_symbol_info` 可返回 `expire_datetime`/`price_tick`/`volume_multiple` |
| P6 | 交易日历 2022-03-07 ~ 2027-01-02 共 1763 行、1172 个交易日 |
| P7 | `get_trading_status` 仍**实测可用**（`NOTRADING`），按 DC-03 本项目仍禁用，代码不依赖 |
| P8 | `TqSim + TqBacktest` 最近 3 个交易日回测至 `BacktestFinished`，免费版可用 |
| P9 | `TqScenario` 十品种保证金增量试算成功（与 DC-05 一致） |
| P10 | 两个 TqApi 会话可同时在线（与 DC-06 一致） |
| P11 | 全市场 77 个品种全部可用、`missing_underlying = []`；3 万元时单手保证金 ≤ 5,000 元的有 33 个 |

- 与设计 §3.10 一致性：`limit_pct` 由 P11 的 `round(upper_limit / pre_settlement − 1, 3)` 计算；
  已配置的 17 个品种中仅 SA 由 0.071 修正为 0.07（本次实测），其余不变。
- 历史实测第 4、6、7、8、12 条本次仍未复测（不影响第二代实现，相关实现均有单独门禁）。

## 表外品种归类（任务 1 c9 前置，设计 §4.1 的"表中没有的新品种"）

按"产业链归属最接近的板块"，`cluster` 取品种代码自身（`scripts/discover_products.SECTOR_CLUSTERS` 同步登记）：

| 品种 | 中文名 | 交易所 | 归入板块 | 依据 |
| --- | --- | --- | --- | --- |
| ZC | 郑煤 | CZCE | 黑色建材 | 动力煤，与煤焦 j/jm 同属煤炭产业链 |
| bb | 胶板 | DCE | 黑色建材 | 建筑/家具板材（建材） |
| fb | 纤板 | DCE | 黑色建材 | 建筑/家具板材（建材） |
| lg | 原木 | DCE | 黑色建材 | 林产建材 |
| ad | 铝合金 | SHFE | 有色金属 | 铝产业链（al/ao） |
| li | 氢氧化锂 | GFEX | 新能源材料 | 锂电材料（si/lc/ps） |
| pt | 铂 | GFEX | 贵金属 | 贵金属（au/ag） |
| pd | 钯 | GFEX | 贵金属 | 贵金属（au/ag） |
| PL | 丙烯 | CZCE | 能源化工 | 烯烃产业链（pp/l） |
| PR | 瓶片 | CZCE | 能源化工 | 聚酯产业链（TA/eg/PF） |
| bz | 纯苯 | DCE | 能源化工 | 芳烃/苯乙烯产业链（eb） |
| SO | 葵花籽油 | CZCE | 农产品 | 油脂（y/p/OI） |
| op | 胶版纸 | SHFE | 软商品 | 纸浆产业链（sp） |

中文名取自 2026-12-03 `query_symbol_info`（对应具体合约）。

## 指令文件修订（2026-12-03，使用者授权）

- 问题：`0-总控` 第八节原先把服务器系统层配置（Docker/chrony/部署目录）与备份等运维动作全部列为使用者本人操作，
  实际推进中使用者书面授权由 AI 代办；逐次询问会导致流程停摆。
- 改法：把第八节改为 A/B 两类。A 类（SSH 客户端配置、服务器系统层安装与只读诊断、备份归档、空模板、本项目进程启停）
  由 AI 直接代办并在 `log.md` 记录；B 类（凭据取值与设置、`[broker]` 费率、`approvals/` 下批准文件与 `SHADOW_TARGET.json`、
  报备与资金、`capital_cny`、解除 halted、paper 阶段机器电源、发送 00 审查指令）仍只能使用者本人。
  同时把第七节第 6、7 条改为只针对 B 类。
- 边界：不修改规则页第四节 C1/C8，不修改 K13（凭据只从环境变量读取、不落盘、不打印），
  不放松任何验收门槛与阶段闸门；`approvals/` 仍为 AI 禁写区。
- 影响：`plan/0-总控-每次发这个.txt` 第七节第 6、7 条与第八节；规则页不变。



## DC-10 策略日终读取口径：`next_trading_day` 与 `on_day_end` 的时点（2026-12-05）

- 问题：设计 §5.7 要求 E 在"每周最后一个交易日日终"排名、§5.9 要求 I 在日终判定 ry 与
  候选有效期，但 `StrategyContext` 没有提供"下一交易日"，策略无法区分本周最后一个交易日；
  同时 §5.1 规定 `on_day_end` 中 `ctx.regime()/ctx.adx_d()/ctx.term()` 返回"包含交易日 d 的
  日终结果"，而原引擎没有 `on_day_end` 调用与期限结构读取路径（`term()` 恒为 None）。
- 证据：任务 3 的引擎只调用 `strategy.on_bar`；`StrategyContextView.term` 直接返回 None；
  任务 4 需要 `next_main` 与 `term` 口径（规则页 Q6：日终类输入作用于下一交易日）。
- 改法：
  1) `StrategyContext` 增加 `next_trading_day() -> int`；回测引擎用交易日历实现。
  2) 引擎在每个交易日最后一根 1H 结算后调用各策略 `on_day_end(ctx, d)`；调用期间
     `ctx.regime()/ctx.adx_d()` 返回包含 d 的日终结果，`ctx.term()` 返回按 d 及之前最近日线
     计算的 ry；这些结果按 §5.2 作用于 d 之后第一个交易日，`on_bar` 中读取的仍是前一交易日
     日终结果。
  3) 期限结构 ry 用主力与次主力当日日线收盘价（次主力选取复用 `select_next_contract`，与任务 1
     的 `next_main` 同一规则），流动性保护不满足或不可用时为 None。
- 影响的设计章节：`00-overview.md` §2.6、`03-strategy.md` §5.1、§5.7、§5.9。
- 不涉及规则页第四节的不可变约束。



## DC-11 目标函数的 sensitivity 与折内尺度选择（2026-12-05）

- 问题：§7.2 把目标函数写成 `Calmar_IS × (1 − sensitivity) − penalty_trades`，但 §7.4 第 3 条把扰动定义为
  "**选中尺度**的取值 × (1 ± 20%)"，第 4 条又把参数平原定义在"拼接样本外"上。选择尺度之前不存在
  "选中尺度"，选择阶段无法定义 sensitivity，设计自相矛盾。
- 证据：`backtest/walkforward.py:pick_scale` 以 `sensitivity_value=0` 调用 `objective`；参数平原由
  `--perturb` 诊断（`backtest/walkforward.py`、`backtest/run.py`）在拼接样本外上计算并写入 run 目录。
- 改法：§7.2 明确 objective 中的 sensitivity 是 §7.4 第 4 条的参数平原诊断（选中尺度 ±20%、拼接样本外），
  在尺度选择之后计算并报告；折内尺度选择用 `Calmar_IS − penalty_trades`。§7.4 第 4 条仍是 §7.5 的
  强制验收条件，门槛不放松。
- 影响章节：`05-backtest-rollout.md` §7.2、§7.4 第 4 条。

## DC-12 样本内 Walk-Forward 的预热窗口（2026-12-07）

- 问题：§7.1 原文要求样本内选尺度时 `history_start` = 数据最早交易日，样本外整段运行也从数据起点预热。
  实测（`logs/tmp/timing_out.txt`、`logs/tmp/stage_timing_out5.txt`）每折每尺度从数据起点全量重放时，
  第 0 折 6,297 s、按此推算 12 折 × 3 尺度需 50–60 h，超出作业 12 h 上限；而样本内选尺度只需要一个
  足以完成全部预热的窗口（预热完成后各窗口满长度，递推类指标已收敛到需求 + 10 日缓冲以内）。
- 证据：`backtest/walkforward.py::warmup_start` 与 `execute_walkforward(is_warmup_days=130)`；
  `backtest/engine.py::_warmup_requirements` 计算全部启用策略与池统计的最大需求为 1D 120 个交易日
  （`warmup_bars()` 全策略全尺度实测最大 1d 120、h4 200≈67 日、1h 300 根≈43 日；另含 Regime EMA60+5=65、
  流动性 20、相关性 60），130 个交易日 ≥ 120 + 10 个交易日缓冲。
- 改法：§7.1 明确样本内 `history_start` = max(数据最早交易日, 折内起点前 `IS_WARMUP_TRADING_DAYS`=130 个交易日)，
  样本外仍从数据最早交易日预热；入口把预热窗口计入 fold 缓存键，并用
  `tests/test_walkforward_warmup.py::test_is_warmup_window_covers_all_strategy_requirements` 断言
  `130 ≥ 最大预热需求 + 10`，策略预热需求增大时测试失败、必须同步扩窗。
  预热充分性的既有保证（§7.1 预热充分测试、`scripts/audit.py` X2）不放松。
- 影响章节：`05-backtest-rollout.md` §7.1（预热与样本边界）。
- 不涉及规则页第四节的不可变约束，不放松 §7.5 门槛。

## DC-13 S3 的冷启动口径：按样本外起点而非每折（2026-12-08）

- 问题：§7.3 S3 把「任一折首笔信号距折起点 > 40 个交易日且同期 ACTIVE ≥ 3」判 FAIL；但 §7.1 规定
  样本外整段连续运行、折边界只切换尺度（持仓、冷却、`AccountGuard`、净值单位跨折延续），逐折不存在冷启动。
  折边界是人为切点，单策略在保守尺度下信号本就稀疏，40 个交易日的间隔属于正常信号分布，
  逐折口径会产生假告警并把整次运行判为无效。
- 证据（R-A 正式 wf，2026-12-08 完成）：`runs/R-A/auto-wf-20261207-200839`（`--scale auto`，trials 3）
  的 `sanity.json` 唯一 FAIL 项是 S3「折6:首信号+49日/ACTIVE 26」。同一次运行的漏斗实测：
  样本外首笔 TRIGGERED 在 `20200103`（距 `trade_start` `20200102` 只有 1 个交易日）；
  逐折首笔距离 / 折内 TRIGGERED 合计 = 折0 +1/936、折1 +8/88、折2 +1/49、折3 +0/1395、折4 +12/36、
  折5 +0/26、折6 +49/23、折7 +0/23、折8 +1/1473、折9 +0/1708、折10 +1/1508、折11 +0/429
  （统计脚本 `logs/tmp/diag_ra_1208b.py` 读取同一 run 的 `funnel.json` 与 `folds/oos.json`，
  输出 `logs/tmp/diag_ra_1208b.txt`）。折 6 使用 conservative 尺度，该折样本内各尺度笔数为
  conservative 5 / normal 17 / aggressive 36；同时 S1 PASS（68 个品种、最长无效连续交易日 < 20），
  说明稀疏来自尺度选择而不是数据缺口或预热不足。
- 改法：S3 的 FAIL 判定改为「样本外首笔 TRIGGERED 距 `trade_start` > 40 个交易日且同期 ACTIVE ≥ 3」，
  即冷启动的唯一真实位置；逐折首笔信号距离与每月笔数继续作为报告指标。另补一条更严的条件：
  「某折整折 TRIGGERED = 0 而其他折 TRIGGERED ≥ 10，且该折起点起 40 个交易日窗口内 ACTIVE ≥ 3」
  判 FAIL，对应 §7.4 第 11 条的「某折 TRIGGERED 为 0 而其他折正常」反常特征。
  `backtest/sanity.py` 同步实现；`tests/test_sanity.py` 用 D-69 回归用例守住两个方向
  （后折 49 日稀疏 → PASS、样本外起点稀疏 → FAIL、整折零信号 → FAIL、窗口内池子未建立 → PASS）。
- 影响章节：`05-backtest-rollout.md` §7.3（S3 行）。
- 不涉及规则页第四节不可变约束；§7.4、§7.5 的收益/风险判据与门槛未改动。



## DC-14 影子账本的止损管理与真实持仓一致（2026-12-10）

- 问题：设计 §4.7 只写明影子账本「按与真实成交相同的撮合规则（§7.1）开平仓」，未明确影子仓位的止损是否也按 §4.6
  状态机（初始止损 → 保本 1.5R → 吊灯 2.5×ATR → 阶梯、时间止损）管理。实现按「只在初始止损平仓」处理，
  导致任何使用保本/吊灯/阶梯止损的策略在影子账本中几乎全部以 -1R 收场：有利方向走到 1.5R 以上的交易不会把止损
  上移，回撤后仍按初始止损离场，而真实成交在同一路径上会在保本/吊灯处离场。`HALT_NEW` 的「影子账本期间累计 > 0R」
  与策略暂停的「影子累计 ≥ +2R」因此实际不可达，违反规则页 Q5（回测中 HALT_NEW、策略暂停必须有可达的恢复路径）
  与设计 §7.10 的 P2/P4。
- 证据（R-B 正式 wf，`runs/R-B/auto-wf-20261209-192656`，`--scale auto`，sanity WARN）：
  - 影子交易 940 笔，平仓原因 `SHADOW_STOP` 867 / `SHADOW_END` 61 / `SHADOW_EXIT` 12；仅 16 笔为正，均值 **-1.009R**。
  - 策略暂停（`20200807`，连续 6 笔亏损）后 848 笔影子交易累计 R 从未 > 0（最大 0.0，最小 -957.37），暂停持续 1311 个交易日。
  - 同一运行 12 笔真实成交中 5 笔 `mfe_r ≥ 1.5`（触发保本）；这 5 笔在「只按初始止损」口径下都会变成 -1R：
    真实合计 +2.68R → 初始止损口径 -11.7R（`logs/tmp/rb_real_vs_shadow.py`）。
- 改法：影子仓位的止损按 §4.6 与真实持仓同一状态机管理（初始止损、保本 1.5R、吊灯 2.5×ATR、阶梯、时间止损 T、
  节前处理），策略 `EXIT` 与反向 `ENTRY` 同样作用于影子仓位。实现：`cta/stops.py::StopManager.on_shadow_fill`
  与 `backtest/shadow.py` 内的独立 `StopManager` 实例（与真实持仓的位置字典互不影响）。
- 影响章节：`02-risk.md` §4.7「回测中的恢复路径」的影子账本条目；`05-backtest-rollout.md` §7.1「时序」第 3 条。
- 不涉及规则页第四节不可变约束；判定门槛（§7.4、§7.5）与试验预算不变，本变更只修正影子 R 的计算口径，
  使其符合「与真实成交相同」的设计意图；修复触及决策范围，研究闸门要求重新发 `00` 取得 PASS。
