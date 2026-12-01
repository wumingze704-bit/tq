# 复核与缺陷记录（只追加）

<!-- 编号 D-xx；每条含状态 OPEN/CLOSED、复现方式、修复提交哈希 -->

## 任务1 机械复核（2026-12-01）

| 命令 | 结果 |
| --- | --- |
| `scripts/guard_run.py --timeout 900 -- .venv/Scripts/python.exe -m pytest tests -q` | `150 passed in 24.11s`（exit 0） |
| `.venv/Scripts/python.exe scripts/check_rules.py` | `违规 0 条，警告 0 条`（exit 0） |
| `.venv/Scripts/python.exe scripts/verify_progress.py` | `V1–V18 全 PASS，FAILURES 0`（exit 0） |

复核抽查：`cta/config.py` 的键名校验与规则页第四节对齐（C2–C7 均抛出含编号的 ConfigError）；
`cta/clock.py` 只用 `quote.trading_time` 与交易日历（未使用付费交易状态接口）；`cta/data/*` 只处理已结算 K 线，
`sanitize_remote` 剔除 `datetime=0` 填充行、`iloc[-1]` 正在形成行与 `close=NaN` 无成交行；`RollMap.adjusted`
每次由原始数据重算且只使用 `trading_day ≤ E` 的换月记录（锚点性质由 `test_anchor_no_future` 覆盖）。
本次未涉及 TqSdk 网络调用（K12 运维时段），K1–K16 的联网口径留待第 6 步实测会话复核。

## 任务1 对照表（设计条目 → 测试函数）

| 设计条目 | 测试函数 |
| --- | --- |
| §2.5 配置结构/键名/settings 不可变约束 C2–C7 | `tests/test_config.py::test_valid_config_loads`、`test_settings_constraints_rejected[*]`、`test_tier_bound_rejected`、`test_c7_period_rejected` |
| §2.5 未知键/缺失键/类型错误/nan 规则 | `test_unknown_key_rejected`、`test_missing_key_rejected`、`test_type_error_rejected`、`test_nan_not_allowed_outside_allowed_fields`、`test_limit_pct_values_are_nan_or_ratio` |
| §1.6 冻结清单 SHA256SUMS | `test_frozen_files_cover_design_list`、`test_load_runtime_ok`、`test_sha_mismatch_rejected` |
| §1.6 overlay 只能收紧 | `test_overlay_tighten_ok`、`test_overlay_loosen_rejected`、`test_overlay_non_whitelist_rejected`、`test_overlay_allow_open_only_false`、`test_overlay_scale_only_conservative` |
| §2.6 核心数据结构字段 | `tests/test_models.py::test_field_lists`、`test_frozen_flags`、`test_position_defaults` |
| §3.6 交易日归属（夜盘/跨午夜/节前） | `tests/test_clock.py::test_day_bar_trading_day_is_same_day`、`test_night_bar_belongs_to_next_trading_day`、`test_after_midnight_belongs_to_next_trading_day`、`test_holiday_closed_days` |
| §3.8 定时结算 T_end + settle_delay_s、时段末尾、时段首根 | `test_bar_end_includes_break`、`test_settle_time_adds_delay`、`test_session_end_and_first_bar`、`test_slots_of_trading_day`、`test_closed_slots_and_bars` |
| §3.6 H4 两种分组（时段/时间窗）一致 | `test_h4_group_windows`、`test_two_h4_grouping_functions_agree`、`tests/test_bars.py::test_resample_h4_with_session_group` |
| §3.6 槽位归一量能 vol_ratio（不含当日、样本 < 10 为 NaN） | `tests/test_indicators.py::test_vol_ratio_slot_and_exclusion`、`test_vol_ratio_small_sample_is_nan` |
| §5.1/§5.3 指标手算口径（SMA/EMA/Wilder ATR/Donchian/BOLL/BBW/RSI/ADX/Keltner） | `test_sma_hand_example`、`test_ema_hand_example`、`test_atr_wilder_hand_example`、`test_donchian_excludes_current_bar`、`test_bollinger_and_bbw`、`test_bbw_rank_hand_example`、`test_rsi_directions`、`test_adx_bounds`、`test_keltner_band_width_uses_atr` |
| K4 无未来函数（截断不变性）与平移不变性 | `test_no_future_function_truncation_invariance`、`test_shift_invariance_under_price_offset` |
| §5.2 日线方向 UP/DOWN/FLAT、d 作用于 d 之后 | `tests/test_regime.py::test_uptrend_is_up`、`test_downtrend_is_down`、`test_flat_market_is_flat`、`test_align_to_next_trading_day`、`test_regime_for_day_ignores_same_day` |
| §3.3 原子写入与元数据 | `tests/test_store_sync.py::test_atomic_write_and_end_filter`、`test_append_upserts_same_datetime`、`test_rolls_roundtrip` |
| §3.4 增量拼接（重叠一致/不一致/缺口）、填充行与 NaN 剔除、去掉正在形成的 K 线 | `test_merge_overlap_identical_and_conflict`、`test_merge_detects_gap`、`test_merge_into_empty_local`、`test_sanitize_drops_fill_forming_and_nan`、`test_sanitize_keeps_last_when_snapshot`、`test_assign_trading_day_uses_calendar` |
| §3.5 前复权（gap 取前一日最后一根有成交 1H、夜盘归新合约） | `tests/test_roll.py::test_gap_uses_last_bar_with_volume`、`test_adjusted_series`、`test_main_contract` |
| §3.5 第 8 条复权锚点（追加 E 之后的换月不影响 E） | `test_anchor_no_future` |
| §3.5 第 7 条复权一致性 ≤ 0.5 跳 | `test_adjusted_consistency`、`tests/test_bars.py::test_check_adjusted_consistency_detects_tick_error`、`test_check_adjusted_consistency_exact_match` |
| §6.2 roll_plan（OI 连续确认、强制期限、强制时取次远合约） | `test_roll_plan_requires_two_confirm_days`、`test_roll_plan_forced`、`test_roll_plan_forced_uses_far_contract`、`test_roll_plan_none_when_main_unchanged` |
| §3.6 H4/1D 合成（open/high/low/close/volume/contract 口径） | `tests/test_bars.py::test_resample_h4_groups_by_window`、`test_resample_1d_aggregates_by_trading_day` |
| §3.7 质量校验每条规则 | `test_validate_price_rules`、`test_validate_raw_positive_only`、`test_validate_monotonic`、`test_validate_session_membership_drops`、`test_validate_spike_marks`、`test_validate_zero_volume_streak` |
| §5.8 期限结构（年化展期收益、次主力、流动性保护、veto/damp） | `tests/test_term.py::test_annualized_roll_yield_sign_and_scale`、`test_select_next_contract_prefers_later_expiry_and_oi`、`test_liquidity_protection`、`test_decide_veto_and_damp` |

## 缺陷记录

- **D-01 CLOSED**：`cta/regime.py` 的日线斜率用 `close` 同时充当 high/low 计算 ATR，导致 `ATR_d` 恒为 0、斜率恒为 NaN、Regime 恒为 FLAT。
  复现：`tests/test_regime.py::test_uptrend_is_up`。修复：`slope_series(high, low, close, cfg)` 使用真实高低价，提交 `e7f9006`。
- **D-02 CLOSED**：`RollMap.adjusted_consistency` 未排除具体合约的无成交行，把无成交行的占位收盘价当作真实价，导致误差误报（实测 895 跳）。
  复现：`tests/test_roll.py::test_adjusted_consistency`。修复：只对 `volume > 0` 的行做逐行校验，提交 `e7f9006`。
- **D-03 CLOSED**：`cta/data/bars.py::session_group` 把上午第二段（10:30–11:30）错归到下午段，与数据驱动分组不一致。
  复现：`tests/test_clock.py::test_two_h4_grouping_functions_agree`。修复：按 12:00 分界划分上午/下午，提交 `e7f9006`。

- **D-04 CLOSED**：`scripts/net_preflight.py` 只用 `quote.datetime` 变化判定连通，非交易时段（15:00–21:00）行情不变，
  预检必然失败并把联网工作误判为 B-NET。复现：2026-12-01 19:50 运行预检，连接与登录成功但 30 秒未收到更新。
  修复：判据改为「行情快照变化 或 K 线数据到达」（`data_ready` / `settled_rows` 纯函数，`tests/test_net_preflight.py`
  新增 2 个用例），提交 `01c6522`。
- **D-05 CLOSED**：`scripts/check_rules.py` 的 R12 把 `TqScenario.scenario_insert_order(` 当成真实委托，
  设计 §3.1 明确保证金试算属于允许用途，属误报。修复：R12 扫描前剔除 `scenario_insert_order(`，
  `tests/test_check_rules.py::test_scenario_insert_order_is_not_r12` 覆盖，提交 `01c6522`。
- **D-06 CLOSED**：`cta/clock.py` 的 `_EPOCH` 用 `datetime(1970,1,1)`（UTC 零点）解释纳秒时间戳，与 TqSdk 的 Unix epoch 口径
  及"北京时间 naive datetime"的约定相差 **8 小时**。复现：快照文件 `KQ.m@DCE.c` 最后一根 1H 柱 `datetime=1796104800000000000`，
  真实北京时间是 2026-12-01 14:00，而 `from_ns` 返回 06:00；`to_ns(2026-12-01 14:00)` 返回 1796133600000000000（差 8 小时）。
  连带影响 `cta/data/bars.py`（H4 分组、时段外剔除）与 `cta/data/sync.py`（`trading_day` 归属，夜盘柱会被判成当日日盘）、
  `cta/stops.py`（节前与收盘时刻判断）。修复：`_EPOCH = datetime(1970,1,1,8,0)`，三处 `pd.to_datetime(..., unit="ns")`
  改为 `from_ns`，新增 `tests/test_clock.py::test_ns_matches_tqsdk_semantics`（固定实测值断言），提交 `0010271` + `f0602f9`。
  验证（真实快照）：2026-11-30 21:00/22:00 柱归属 20261201，日盘柱归属当日，H4 每交易日 3 根。
- **D-07 CLOSED**：`.gitignore` 的 `data/` 规则把 `cta/data/`（整个数据层源码）一并排除，导致任务 1 的
  `store.py`/`sync.py`/`roll.py`/`bars.py`/`term.py` 从未进入版本库（本地能跑、克隆后会缺代码）。复现：`git check-ignore -v cta/data/sync.py`。
  修复：规则改为 `/data/`、`/state/`、`/logs/`（仅仓库根目录），补提交 6 个数据层文件，提交 `f0602f9`。
- **D-08 CLOSED**：`RollMap.adjusted` 以主连 `KQ.m@` 的 1H 作为复权序列价格来源，与具体合约真实价不重合
  （段内 1–2 跳差异、`KQ.m` 零成交行陈旧价 20230410、换月日 1 天偏差，最大 661 跳），使 §3.5 第 7 条的
  `复权价 − adj == 真实价 ≤ 0.5 跳` 门禁在真实数据上 17/17 品种不通过（`c5` 无法验收）。
  复现：`scripts/sync_data.py --from-raw data/raw/20261201`（改造前 `watch_products` 17 个、`max_error_ticks` 2–661）。
  修复：设计变更 DC-08（信号序列由具体合约 1H 按换月表拼接），新增 `RollMap.spliced` /
  `RollMap.splice_diagnostics` / `RollMap.roll_alignment`，测试
  `tests/test_roll.py::test_spliced_uses_concrete_contract_prices`、`test_spliced_drops_zero_volume_rows`、
  `test_splice_diagnostics_counts_dropped_zero_volume`、`test_roll_alignment_detects_roll_table_lag`。
  修复后 `max_error_ticks = 0.0`（17/17），`watch_products` 为空。
- **D-09 CLOSED**：`scripts/sync_data.py` 缺少 `sys.path` 引导，直接运行 `python scripts/sync_data.py` 报
  `ModuleNotFoundError: No module named 'cta'`（只有设了 `PYTHONPATH=.` 才能跑；另设 `PYTHONPATH=.` 会让
  `tests/test_verify_progress.py::test_all_pass` 的子进程误导入真实 `cta.config` 而失败）。
  修复：与 `snapshot_raw.py` / `probe_tqsdk.py` 一致，把 `future/` 插入 `sys.path`；此后不依赖 `PYTHONPATH`。

## 任务2 机械复核（2026-12-01）

| 命令 | 结果 |
| --- | --- |
| `scripts/guard_run.py --timeout 900 -- .venv/Scripts/python.exe -m pytest tests -q` | `249 passed in 22.79s`（exit 0） |
| `.venv/Scripts/python.exe scripts/check_rules.py` | `违规 0 条，警告 0 条`（exit 0） |
| `.venv/Scripts/python.exe scripts/verify_progress.py` | `V1–V18 全 PASS，FAILURES 0`（exit 0） |

复核抽查：`cta/universe.py`、`cta/risk.py`、`cta/stops.py`、`cta/guard.py`、`cta/fuse.py`、`cta/portfolio.py`、
`cta/strategies/base.py` 均无 `import tqsdk` / `from tqsdk`（`Select-String` 无命中）；所有阈值取自 config 对象；
§4.5 的校验顺序即 `risk.CHECK_ORDER`；§4.6 的阶段常量、止损单调（多头 max / 空头 min）与换月平移（只平移价格字段、
`r_price` 与 `r_money` 不变）与设计一致；`UniverseFilter.status` 在未计算时返回 `EXCLUDED`（失败即保守）；
§5.11 尺度只向保守方向移动。本次未新增设计变更，未发现新缺陷，无研究判定受影响。

## 任务2 对照表

| 设计条目 | 测试函数 |
| --- | --- |
| §4.2 规则 1 主力合约可交易 | `test_universe.py::test_rule1_expiry_excludes` |
| §4.2 规则 2 单手保证金预估 ≤ 5,000 | `test_rule2_margin_cap_excludes`、`test_rule2_missing_rate_excludes_and_warns` |
| §4.2 规则 3 流动性（10 万/5 万两档） | `test_rule3_liquidity_watch_and_exclude` |
| §4.2 规则 4 风险可行性（点数×乘数+手续费 ≤ 550） | `test_rule4_feasibility_units_points_times_multiplier_plus_fee` |
| §4.2 规则 5 价格颗粒度 | `test_rule5_granularity_watch` |
| §4.2 规则 6 封板剔除 5 日 | `test_rule6_limit_lock_excludes_and_countdown`、`test_is_limit_locked` |
| §4.2 规则 7 数据完整 | `test_rule7_data_gap_watch` |
| §4.2 规则 8 最小开仓手数 | `test_rule8_min_open_volume_excludes` |
| §4.2 保证金来源（回测真实价格 / quote.margin 回退 / TqScenario 失败回退告警） | `test_backtest_margin_uses_real_price_not_adjusted`、`test_quote_margin_source_and_fallback` |
| §4.3 板块与相关性簇限额、60 日复核 | `test_group_limits_cluster_and_sector`、`test_correlation_clusters_merges_high_correlation` |
| §4.2 结果作用于下一交易日（有效日/状态查询） | `test_universe_filter_effective_day_and_status` |
| §4.5 第 1 项 系统状态（熔断/PAUSE/单日亏损/风险度） | `test_risk.py::test_check1_system_state_rejects` |
| §4.5 第 2 项 交易池 ACTIVE | `test_check2_universe_rejects_non_active` |
| §4.5 第 3 项 品种锁（持仓/在途/冷却） | `test_check3_product_lock` |
| §4.5 第 4 项 全局槽位（档位 3/4） | `test_check4_global_slots_tier` |
| §4.5 第 5 项 策略槽位与 allow_open | `test_check5_strategy_slots_and_allow_open` |
| §4.5 第 6 项 板块限额 | `test_check6_sector_and_cluster_limits` |
| §4.5 第 7 项 单手保证金红线 | `test_check7_per_lot_margin_cap` |
| §4.5 第 8 项 总保证金 45% / 50% | `test_check8_total_margin_target_and_hard` |
| §4.5 第 9 项 单笔风险 R_max | `test_check9_risk_money_cap` |
| §4.5 第 10 项 组合 Heat | `test_check10_heat_cap` |
| §4.5 第 11 项 止损距离下限 | `test_check11_stop_distance_floor` |
| §4.5 第 12 项 市场状态（时段/新鲜度/价差/涨跌停/开盘延迟） | `test_check12_market_state` |
| §4.5 第 13、14 项 换月窗口与节假日 | `test_check13_and_14_roll_and_holiday` |
| §4.5 第 15 项 资金余量 | `test_check15_available` |
| §4.5 批内累计保证金与 Heat、被拒不占用 | `test_batch_accumulates_margin_and_heat` |
| §4.4 末尾槽位取 min（CAUTION / conditional / overlay） | `test_caution_tightens_slots_risk_and_heat`、`test_conditional_and_overlay_slots` |
| §4.5 占用/释放/成交/平仓/保本记账 | `test_release_fill_close_flow`、`test_release_restores_capacity` |

| §4.6 止损距离 clip 与取整 | `test_stops.py::test_clip_stop_distance_bounds_and_rounding` |
| §4.6 成交定止损与 1R 金额 | `test_on_fill_sets_initial_stop_and_r_money` |
| §4.6 保本 1.5R 与取整（含空头） | `test_breakeven_triggers_at_1_5r_and_rounds_up`、`test_short_side_symmetry` |
| §4.6 吊灯 ATR 下限与 TRAILING | `test_chandelier_uses_entry_atr_floor_and_moves_to_trailing` |
| §4.6 止损单调 | `test_stop_is_monotonic_and_never_retreats` |
| §4.6 入场根参与、bars_held 只计有成交 | `test_bars_held_counts_only_bars_with_volume` |
| §4.6 时间止损 | `test_time_stop_exits_when_mfe_stays_below_half_r`、`test_time_stop_keeps_position_when_mfe_above_half_r` |
| §4.6 节前处理（仅 INITIAL、14:50） | `test_holiday_exit_only_for_initial_at_exit_time`、`test_holiday_exit_skips_breakeven_and_trailing` |
| §4.6 触发机制（盘口确认 / 连续 3 次 / bid 无效即触发） | `test_trigger_requires_book_confirmation_when_bid_valid`、`test_trigger_immediately_when_bid_below_stop`、`test_limit_down_nan_bid_triggers`、`test_no_trigger_when_last_above_stop_and_counter_resets`、`test_short_trigger_uses_ask_side` |
| §4.6 冷却期 | `test_cooldown_after_stop_exit` |
| §4.6 / §6.2 ROLLING 三条返回与 ROLL_ABORT | `test_roll_returns_to_phase_before_roll_and_preserves_r`、`test_roll_abort_closes_position` |
| §4.4 净值单位（入金/出金） | `test_guard.py::test_nav_units_and_deposit_continuity`、`test_withdraw_does_not_move_nav` |
| §4.7 NORMAL↔CAUTION、HALT_NEW、FLATTEN/LOCKED | `test_caution_and_recover`、`test_halt_new_at_twelve_percent`、`test_flatten_locked_and_manual_reset` |
| §4.7 halt_trigger 重新武装（不振荡） | `test_halt_rearm_no_oscillation`、`test_manual_resume_also_rearms` |
| §4.7 单日亏损 | `test_day_loss_lock_and_new_day_reset` |
| §4.7 策略连亏降档/暂停/影子恢复 | `test_strategy_loss_demote_pause_and_shadow_resume`、`test_strategy_win_resets_and_new_high_clears_demotion` |
| §4.7 保证金风险度两档 | `test_risk_ratio_blocks_and_reduce_order` |
| §6.3 状态持久化字段 | `test_snapshot_contains_state_fields` |
| §4.8 DISCONNECTED / DATA_STALE | `test_fuse.py::test_disconnected_triggers_after_30s_and_recovers_after_60s`、`test_disconnect_not_checked_outside_session`、`test_data_stale_is_per_product` |
| §4.8 ORDER_REJECT / POSITION_MISMATCH | `test_order_reject_blocks_next_day_clears`、`test_position_mismatch_blocks_globally_until_reconciled` |
| §4.8 PRICE_SPIKE（本根与下一根） | `test_price_spike_blocks_this_and_next_bar`、`test_price_spike_ignored_outside_session` |
| §4.8 ORDER_RATE（只计开仓） | `test_order_rate_counts_open_orders_only`、`test_order_rate_cancel_limit` |
| §4.8 EXCEPTION 与重启对账 | `test_exception_fuse_and_restart_reconcile` |
| §5.1 通用信号状态机全部迁移 | `test_strategies_base.py::test_state_machine_lifecycle`、`test_context_loss_returns_to_gated`、`test_invalid_transition_raises` |
| §5.1 Strategy 参数加载与快照恢复 | `test_strategy_loads_scale_params_and_snapshot`、`test_aggressive_scale_differs` |
| §5.1 止损距离统一约束（策略只给 stop_raw） | `test_size_stop_dist_clips_to_atr_bounds` |
| §5.1 信号 id 与 ENTRY/EXIT 字段 | `test_entry_signal_id_and_stop_distance`、`test_exit_signal_has_no_stop` |
| §5.10 第 1 条 先退出后开仓 | `test_portfolio.py::test_exits_are_emitted_before_entries_and_free_slot` |
| §5.10 第 2 条 品种锁 | `test_product_lock_blocks_other_strategy`、`test_non_owner_exit_is_ignored` |
| §5.10 第 3 条 同品种冲突 | `test_opposite_entries_same_product_are_all_dropped`、`test_same_direction_keeps_highest_priority` |
| §5.10 第 4 条 反向信号不反手 | `test_reverse_signal_does_not_flip_position` |
| §5.10 第 5 条 排序与并列 | `test_ranking_and_tie_break_by_risk_money` |
| §5.10 第 6、7 条 逐笔校验与被拒影子账本 | `test_watch_status_signal_rejected_into_shadow`、`test_strategy_allow_open_false_blocks`、`test_pending_product_is_not_opened_twice` |
| §5.11 尺度切换（CAUTION / conditional / overlay 只收紧） | `test_caution_forces_conservative_scale` |
| 验收 c4 端到端（开仓→保本→吊灯→离场 / 换月） | `test_trade_path.py::test_full_path_open_breakeven_trailing_exit`、`test_roll_path_returns_to_breakeven_with_preserved_r` |


## 准备第 6~7 步 机械复核（2026-12-01）

| 命令 | 结果 |
| --- | --- |
| `scripts/guard_run.py --timeout 900 -- .venv/Scripts/python.exe -m pytest tests -q` | `252 passed in 24.46s`（exit 0） |
| `.venv/Scripts/python.exe scripts/check_rules.py` | `违规 0 条，警告 0 条`（exit 0） |
| `.venv/Scripts/python.exe scripts/verify_progress.py` | `V1–V18 全 PASS，FAILURES 0`（exit 0） |
| `scripts/guard_run.py --timeout 45 -- ... scripts/net_preflight.py` | `net_preflight: ok (kline)`（exit 0） |

第 6 步逐项对照 00 第 6 步：P1 主连 1H（10 品种 × 8000 根、槽位分布与槽位时长）、P2 主连 1D（首末日期 + 交易日 00:00 校验）、
P3 quote 字段（17 品种 + 具体合约对照、limit_pct）、P4 `query_his_cont_quotes` n 递减试探、P5 每品种 4 个已下市合约 1H + `query_symbol_info`、
P6 交易日历、P7 `get_trading_status` 原样报错（实测无权限错误，按 K1 仍不使用）、P8 `TqBacktest` 最近 3 个交易日、P9 `TqScenario` 与 `quote.margin` 对比、
P10 双会话。全部写 `progress/probe/probe_20261201.json`，无一项以"未执行"充当通过。

第 7 步对照：17 品种均含 `KQ.m@` 1H/1D 与 `KQ.i@` 1D；换月表 `n=2000`；每个具体合约 1H/1D 按 `(expire−900 天, expire]` 截取；
元数据写 `contracts.json`（`query_symbol_info` + 未下市合约 quote 的 margin/commission）；`calendar.csv`；文件原子写；清单记 sha256；
每个品种独立子进程（900 秒）串行；只保存已结算 K 线（去填充行、去 NaN、去未收盘行）。作业未完成部分在下次会话核对。

设计一致性抽查：`cta/config.py` 仍拒绝未授权键（limit_pct 允许 nan 或 0<值<1，实测 0.05–0.18 合法）；`cta/universe.py` 的 `MarginSource`
为纯逻辑注入，DC-01 的"具体合约 quote"要求由后续 broker 层（任务 5）实现，本次无代码影响；设计文档已按 DC-01~DC-06 同步，未触及不可变约束。

TqSdk 口径抽查：新增脚本全部 `wait_update(deadline=...)`（R8 通过）；`get_kline_serial` 只在 for 循环中订阅一次、`data_length=8000`、
`duration` ∈ {3600, 86400}；无 `time.sleep`、无 `TargetPosTask`、无 `insert_order`、无批量结束进程；凭据只从环境变量读取，输出与清单中无凭据值。


## 任务1 c4–c6 机械复核（2026-12-01）

| 命令 | 结果 |
| --- | --- |
| `scripts/guard_run.py --timeout 900 -- .venv/Scripts/python.exe -m pytest tests -q` | `257 passed in 22.83s`（exit 0） |
| `.venv/Scripts/python.exe scripts/check_rules.py` | `违规 0 条，警告 0 条`（exit 0） |
| `.venv/Scripts/python.exe scripts/verify_progress.py` | `V1–V18 全 PASS，FAILURES 0`（exit 0） |
| `scripts/guard_run.py --timeout 1800 -- ... scripts/sync_data.py --from-raw data/raw/20261201` | `{"date": "20261201", "klines": 1023, "failures": 0, "core_missing": [], "watch_products": []}`（exit 0） |

数据报告（`data/meta/report_20261201.json` 与 `progress/data_manifest/report_20261201.json`，`adjust_mode = concrete-splice`）：

- c4：1023 个 K 线文件（`KQ.m` 1H/1D、`KQ.i` 1D、全部具体合约 1H/1D）导入成功，`failures = 0`，核心 10 品种 `core_missing = []`。
- c5：17 品种复权序列 `max_error_ticks = 0.0`（门禁 ≤ 0.5 跳）；与 `KQ.i@` 日收益相关系数最小为 `cs 0.9737`、
  `bu 0.9764`、`fu 0.9782`，全部 ≥ 0.95，`watch_products = []`；总行数 248,635。
  剔除与缺口：无成交行剔除合计 837 行（fu 586、bu 158、pp 35、SR 21，其余 ≤ 10）；`missing_days = 0`（交易日历内无整日缺失）；
  局部缺口（前后交易日槽位完整而本日缺）每品种 47–108 日、93–194 槽，`missing_slots`（含历史未开夜盘整段）另计；
  换月核对 `roll_events_checked = 301`，与 `KQ.m` 拼接日不一致 2 个（TA、m 的 20230410，系 `KQ.m` 零成交陈旧价），已写入 `roll_alignment_mismatch`。
- c6：核心 10 品种各随机抽 20 根夜盘 + 20 根日盘 1H（共 400 根），交易日归属重算不一致 0，槽位非法 0
  （判据：起点为整点且落在 §3.6 的 21:00–03:00 / 09:00–11:30 / 13:30–15:00 时间窗）。

对照表补充（设计条目 → 测试函数）：

| 设计条目 | 测试函数 |
| --- | --- |
| §3.5 第 4、10 条 信号序列价格取自具体合约拼接（不取 `KQ.m`） | `tests/test_roll.py::test_spliced_uses_concrete_contract_prices` |
| §3.5 第 10 条 无成交行不进信号序列 | `test_spliced_drops_zero_volume_rows`、`test_splice_diagnostics_counts_dropped_zero_volume` |
| §3.5 第 1、11 条 换月表与 `KQ.m` 拼接日核对 | `test_roll_alignment_detects_roll_table_lag` |
| §3.5 第 7 条 复权一致性 ≤ 0.5 跳（拼接口径） | `test_adjusted_consistency` |

TqSdk 口径抽查：本次改动不新增联网调用；`sync_data.py` 的 `--from-raw` 只读快照（不建会话）；拼接只用已结算 K 线，
零成交行与 `datetime=0`/NaN 行均被剔除（K4）；`KQ.m` 不再作为价格来源，符合 K6「主连只看不下单」的分工。

