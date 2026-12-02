stage: research

# 进度摘要（给人看；唯一可信来源是 progress/ledger.json）

## 环境

- 解释器：future\.venv\Scripts\python.exe（Python 3.11.9）
- TqSdk 3.10.6，module_path = future\.venv\Lib\site-packages\tqsdk\__init__.py（check_environment.py status=ready）
- git 仓库根：本仓库（沿用），分支 develop，remote origin https://github.com/wumingze704-bit/tq.git

## 准备步骤

| 步 | 状态 |
| --- | --- |
| 1 环境 | done |
| 2 git 与留档快照 | done（快照提交 5b354c3） |
| 3 提取旧实测并删除旧文件 | done |
| 4 工程骨架与配置 | done |
| 5 进度系统与自检脚本 | done |
| 6 TqSdk 免费版实测 | done（P1–P10 全部 ok，见 `progress/probe/probe_20261201.json`） |
| 7 原始数据快照 | done（`data/raw/20261201`：1041 个文件、0 失败、SHA256 全一致、17 个品种 ok） |
| 8 划定留出集 | done（留出集 2026-06-01 ~ 2026-12-01，研究末端 2026-05-29，`holdout.used=false`） |
| 9 收尾 | done（随每次任务复核更新 last_green_commit） |

## 第 6 步实测摘要（2026-12-01）

| 项 | 结论 |
| --- | --- |
| P1 主连 1H | 10 个核心品种各 8000 根，覆盖 2022-03-03 至 2026-12-01；槽位 09/10/11/13/14/21/22 共 7 个，11:00 槽位实际 120 分钟（含午休） |
| P2 主连 1D | 8000 根，2016-01-05 至 2026-12-01（SA 自 2019-12-06），全部为交易日 00:00 |
| P3 quote 字段 | 17 个品种；主连 `margin`/`commission` 为 None、`expire_datetime` nan；具体合约 margin 如 c 1512.7、rb 2148.3、bu 5240.4、fu 6358.4；limit_pct 已写入配置 |
| P4 换月表 | `n=2000` 完整返回，最早 2018-08-31；10 个品种各 21–44 个合约 |
| P5 历史合约 | 每品种 4 个已下市合约 1H 全部可得；`query_symbol_info` 35 列含 `expire_datetime`/`price_tick`/`volume_multiple` |
| P6 交易日历 | 2022-03-03 至 2026-12-31 共 1174 个交易日，字段 `date`/`trading` |
| P7 交易状态 | 实测返回 `NOTRADING`（可用），但按规则页 K1 与设计 §3.1 仍不使用 |
| P8 TqBacktest | 免费版可用（最近 3 个交易日回测至 `BacktestFinished`） |
| P9 TqScenario | 增量保证金与具体合约 `quote.margin` 完全相等（10 个品种） |
| P10 双会话 | 会话 B 可与会话 A 同时在线，A 仍能完成新请求 |

## 数据快照与留出集

- 目录：`data/raw/20261201/`（kline/1h 503 个、kline/1d 520 个、rolls 17 个、contracts.json、calendar.csv，共 75 MB）
- 清单：`progress/data_manifest/raw_20261201.json` — 1041 个文件、0 失败、SHA256 全部一致；核心 10 品种的换月表合约（21–44 个/品种）1H/1D 齐全
- 快照末端：2026-12-01（10 个核心品种 1H 最后一根已结算柱为 14:00 日盘柱）
- 留出集：**2026-06-01 ~ 2026-12-01**（6 个自然月，一次性，`used=false`）；研究末端 **2026-05-29**
- `data/bars/` 下有旧工程遗留的 parquet（不在 git、未被本项目读取），保留未动用

## 任务状态

| 任务 | 状态 | 检查项 |
| --- | --- | --- |
| 1 基础与数据层 | done | c1–c7 全部 pass（c4/c5/c6 于 2026-12-01 用真实快照验收，见 reviews.md） |
| 2 风控与组合 | done | c1–c4 pass |
| 3 回测引擎 | done | c1–c6 全部 pass（`backtest/{engine,costs,metrics,walkforward,montecarlo,verify_tq,run}.py` + `cta/broker/{base,sim}.py`；310 passed；c3 诊断 run `runs/diag/normal-diagnostic-20261201-233705`） |
| 5 实盘工程与本地模拟 | pending | — |

## 数据层验收摘要（任务1 c4–c6，2026-12-01）

- `scripts/sync_data.py --from-raw data/raw/20261201`：1023 个 K 线文件、0 失败、核心 10 品种齐全
- 复权序列（`adjust_mode = concrete-splice`，具体合约 1H 按换月表拼接）：17 品种共 248,635 行，
  `max_error_ticks = 0.0`（门禁 ≤ 0.5 跳），与 `KQ.i@` 日收益相关系数 0.9737–0.9961（全部 ≥ 0.95，无 WATCH）
- 剔除与缺口：无成交行剔除 837 行；`missing_days = 0`；局部缺口每品种 47–108 日；换月核对 301 次、2 次与 `KQ.m` 拼接日不一致（已记录）
- 交易日与槽位抽查：10 品种 × 40 根（夜盘 20 + 日盘 20），交易日 0 错、槽位 0 错
- 报告：`data/meta/report_20261201.json`（副本 `progress/data_manifest/report_20261201.json`）

## 回测引擎验收摘要（任务3，2026-12-01）

- 交付：`cta/broker/base.py`（Broker 抽象）、`cta/broker/sim.py`（1H 撮合）、`backtest/engine.py`（事件驱动引擎）、
  `backtest/metrics.py`、`backtest/walkforward.py`、`backtest/montecarlo.py`、`backtest/verify_tq.py`、`backtest/run.py`、
  `tests/fixtures/dummy_strategy.py`，以及 `tests/test_{sim_broker,engine,metrics,walkforward,montecarlo,run_guard}.py`。
- 机械复核：pytest `310 passed`、`check_rules` 违规 0/警告 0、`verify_progress` V1–V18 全 PASS。
- c3 诊断运行（哑策略，仅验证引擎）`runs/diag/normal-diagnostic-20261201-233705`：4 折、63 笔、最大回撤 14.6%、
  `meta.trials=0`、`data_end=20260529`（≤ research_end）。
- c4 确定性：同配置两次运行 `runs/diag/normal-diagnostic-20261201-233926` 与 `...-233955` 的
  `metrics.json` / `trades.csv` / `equity.csv` 逐字节一致。
- c5 交叉验证 `progress/probe/verify_tq_20261201.json`：status=executed、窗口 20260201–20260529、
  c/m 各 519 根 1H、`signal_match=1.0`；TqSim 委托撮合对比留给任务 5（`cta/broker/tq.py`）。

## 设计变更（DC）

- DC-01 主连 quote 的 `margin`/`commission` 为空 → 一律取具体合约
- DC-02 CZCE 三位代码十年歧义 → 具体合约按 `(expire_datetime − 900 天, expire_datetime]` 截取
- DC-03 `get_trading_status` 实测可用但仍禁用
- DC-04 1H 槽位与换月表覆盖范围实测值
- DC-05 TqScenario 增量保证金 = 具体合约 quote.margin
- DC-06 两个 TqApi 会话可同时在线
- DC-07 `config/costs.toml` 以 2026-12-01 行情实测值占位（待使用者开户后替换）
- DC-08 复权信号序列改由具体合约 1H 拼接（`KQ.m` 不作价格来源；门禁不变）

## blockers

- B-SNAP（owner=ai，**closed**）：原始快照已完成并核对（1041 文件、0 失败、SHA256 一致）
- B-FEE（owner=user，open）：`config/costs.toml` 现为行情实测占位值（DC-07），开户后必须替换

## 配置中的占位值（待替换）

- `config/costs.toml`：17 个品种的 `open_fee` / `close_fee` / `close_today_fee` / `broker_margin_rate` 已按 2026-12-01 行情实测值填写
  （手续费 1.0–3.2 元/手，保证金率 0.06–0.16，`fee_type = per_lot`），见 decisions.md DC-07。
  **这是交易所/行情口径的占位值**，期货公司实收通常更高；使用者开户后必须替换，否则 R-P 不能冻结（B-FEE 仍 open）。
- `config/settings.toml`：`roll.broker_extra_days` 仍为 0（期货公司一般不强制提前换月），有要求时由使用者修改。

## 下一步

- 任务 1、2、3 已完成 → `stage = research`。下一步按 4 号指令做研究轮次（E 延后）：
  R-A / R-B（batch 1）→ R-C（batch 2）→ R-D（batch 3）→ R-P（batch 4，冻结前需使用者填真实费率 B-FEE）
  → R-H 留出集一次性检验（batch 5）。
- 真实策略 A–D 仍是 4 号指令的实现工作（`cta/strategies/*.py` 目前只有接口与空实现）。

## 使用者本人要做的事

1. 开户后把 `config/costs.toml` 的占位费率替换为期货公司实际费率（当前为 2026-12-01 行情实测占位，见 DC-07），R-P 冻结前必须完成。
2. 快照完成后把 `future/data/raw/` 另行备份（免费接口只能取最近 8000 根，过期数据无法重新获取）。

## 研究进展（2026-12-02，会话 3）

| 轮次 | 状态 | 预登记 | 试验 | 结论 |
| --- | --- | --- | --- | --- |
| R-A 策略 A | failed | 4406218 | 6 | 三项主门槛不通过（压力 PF 0.323、盈亏比 0.488、16 笔），跨品种 0/3 |
| R-B 策略 B | pending（已实现、已预登记） | e6f94b1 | 0 | WF 未跑 |
| R-C 策略 C | pending（已实现，待预登记） | — | 0 | — |
| R-D 策略 D | pending（已实现、未预登记） | — | 0 | — |
| R-P 组合 | pending | — | 0 | — |
| R-H 留出集 | pending | — | 0 | — |

- R-A 正式运行：`runs/R-A/auto-wf-20261202-184700`（trials=3、selected_scale=normal、
  逐折 conservative/conservative/aggressive/normal、data_end=20260529、CAGR −4.24%、最大回撤 10.42%）。
  首跑 `...-073343` 因 D-16 作废（试验仍计）。诊断见 `progress/probe/R-A_diag_20261202.json`。
- D-16（CLOSED）：WF 拼接净值折界重置 + 定投口径错误 → 改为折内单位净值、折间复利（提交 9859643）。
- 诊断提速：固定逐折尺度时跳过样本内比较（提交 dae97fc），11 项诊断由约 7 小时降至 13 分钟。
- 下一步：R-B 运行 `--scale auto`（trials += 3），随后 R-C 预登记与运行、R-D。
