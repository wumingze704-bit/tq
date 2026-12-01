stage: build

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
| 6 TqSdk 免费版实测 | deferred（本次会话 19:30 仍处于运维时段 18:55–19:35，未联网） |
| 7 原始数据快照 | deferred（同上；因此任务 1 的 c4–c6 阻塞） |
| 8 划定留出集 | deferred（依赖第 7 步） |
| 9 收尾 | done（进行中，随每次任务复核更新 last_green_commit） |

## 任务状态

| 任务 | 状态 | 检查项 |
| --- | --- | --- |
| 1 基础与数据层 | in_progress | c1 pass、c2 pass、c3 pass、c7 pass；c4/c5/c6 blocked（等原始快照） |
| 2 风控与组合 | done | c1 pass（pytest 全绿 + 七个模块无 tqsdk 导入）、c2 pass（对照表见 reviews.md）、c3 pass（V11）、c4 pass（端到端与换月路径） |
| 3 回测引擎 | pending | — |
| 5 实盘工程与本地模拟 | pending | — |

任务 2 已交付：

- `cta/universe.py`：§4.2 八条入池规则（含封板判定与 5 日剔除倒计时）、§4.3 板块/相关性簇限额与 60 日相关性复核、
  `MarginSource` 抽象（回测=真实价格×乘数×broker_margin_rate×margin_markup；`quote.margin` 回退；TqScenario 失败回退并告警）。
- `cta/risk.py`：§4.5 十五项顺序校验（`CHECK_ORDER`）、§4.4 末尾槽位取 min、批内保证金与 Heat 累计、
  占用/释放/成交/平仓/保本记账。
- `cta/stops.py`：§4.6 状态机（PENDING_ENTRY→INITIAL→BREAKEVEN→TRAILING→ROLLING/PENDING_EXIT→CLOSED）、
  止损距离 clip 与取整、成交定止损、保本/吊灯/时间止损/节前处理、双重确认与连续 3 次越过、冷却期、§6.2 换月平移。
- `cta/guard.py`：§4.4 净值单位（入金/出金折算份额）、§4.7 五态状态机与 halt_trigger 重新武装、单日亏损、
  策略连亏降档/暂停/影子恢复、风险度两档降仓。
- `cta/fuse.py`：§4.8 七种熔断与解除，ORDER_RATE 只计开仓报撤单。
- `cta/strategies/base.py`：§5.1 Strategy 抽象与 StrategyContext、通用信号状态机、`stop_raw` 统一约束与信号构造。
- `cta/portfolio.py`：§5.10 七条仲裁规则、§5.11 尺度切换、影子账本。

## 复核（2026-12-01 任务2）

- `pytest tests -q`（经 guard_run，900 秒）：249 passed
- `scripts/check_rules.py`：违规 0 条，警告 0 条
- `scripts/verify_progress.py`：V1–V18 全 PASS，FAILURES 0
- 缺陷：无新增（D-01/D-02/D-03 已在前一轮 CLOSED）
- 设计变更：无

## 数据快照与留出集

- 原始快照：未生成（`data/raw/` 为空，setup 第 7 步 deferred）
- 留出集：未划定（ledger.data.research_end / holdout 均为空，holdout.used=false）

## blockers

- B-SNAP（owner=ai，open）：原始数据快照未就绪 → 任务 1 的 c4–c6 无法执行；下次会话在运维时段之外先由 00 指令补做第 6~8 步
- B-FEE（owner=user，open）：`config/costs.toml` 的费率与保证金率为 nan，回测成本只能按缺失处理（R-P 冻结前必须完成）

## 仍为 nan 的配置项

- `config/universe.toml`：17 个品种的 `limit_pct`（等待第 6 步 P3 实测写入）
- `config/costs.toml`：17 个品种的 `open_fee` / `close_fee` / `close_today_fee` / `broker_margin_rate`（使用者填写，B-FEE）

## 下一步

按 build 顺序推进任务 3（回测引擎）。任务 1 的 c4–c6 需等原始快照（下次会话避开 18:55–19:35，由 00 指令补做第 6~8 步）。

## 使用者本人要做的事

1. 按期货公司费率填写 `config/costs.toml` 的 `open_fee` / `close_fee` / `close_today_fee` / `broker_margin_rate`，以及
   `config/settings.toml` 的 `roll.broker_extra_days`。
2. 下次会话请避开北京时间 18:55–19:35（天勤运维时段），以便补做第 6~8 步。
3. 第 7 步快照完成后，把 `future/data/raw/` 另行备份（免费接口只能取最近 8000 根）。

