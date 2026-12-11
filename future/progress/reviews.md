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


## 任务3 对照表（设计 §7.1「数据 / 时序 / 成交 / 换月 / 资金与交易池」→ 测试函数）

| 设计条目 | 测试函数 |
| --- | --- |
| 数据：信号序列取复权 1H、金额序列取具体合约真实 1H（§3.5 第 7 条） | `tests/test_engine.py::test_single_uptrend_hand_calc`、`tests/test_sim_broker.py::test_fill_price_uses_real_price_not_adjusted` |
| 数据：缺口所在交易日不产生信号 | `tests/test_engine.py::test_gap_day_has_no_signals` |
| 数据：Regime 与日线指标只用前一交易日及之前的数据 | `tests/test_engine.py::test_pool_point_in_time`（时点重算）、`tests/test_regime.py::test_regime_for_day_ignores_same_day` |
| 时序第 1 条：结算时止损状态机 → 策略 → 组合仲裁 → 风控 → 待成交意图 | `tests/test_engine.py::test_single_uptrend_hand_calc`（次日开盘成交）、`test_entry_bar_stop_checked_in_engine` |
| 时序第 2 条：日终执行净值、Regime、`roll_plan`、交易池、每月定投 | `tests/test_engine.py::test_deposit_keeps_nav_continuous`、`test_pool_point_in_time`、`test_roll_isomorphic_with_roll_plan` |
| 时序第 3 条：下一根开盘先换月腿、再平仓、最后开仓，随后检查止损 | `tests/test_engine.py::test_roll_isomorphic_with_roll_plan`、`tests/test_sim_broker.py::test_same_bar_stop_priority` |
| 成交：下一根开盘 ± 滑点，禁止同根成交 | `tests/test_sim_broker.py::test_no_same_bar_fill`、`test_single_uptrend_hand_calc`（手算成交价） |
| 成交：时段首根额外滑点 +`slip_session_open_extra` | `tests/test_sim_broker.py::test_session_open_extra_slip`、`test_session_end_signal_fills_next_session` |
| 成交：开仓放弃 `|O − ref| > abandon_dev_atr × ATR` | `tests/test_sim_broker.py::test_entry_abandon_dev`、`test_session_end_signal_fills_next_session` |
| 成交：成交后按 §4.6 成交定止损 | `tests/test_sim_broker.py::test_entry_bar_stop_checked`、`tests/test_engine.py::test_entry_bar_stop_checked_in_engine` |
| 成交：止损成交价 `min(stop, O) − slip`（跳空按开盘价） | `tests/test_sim_broker.py::test_stop_gap_uses_open_price` |
| 成交：同根止损优先于其他离场 | `tests/test_sim_broker.py::test_same_bar_stop_priority` |
| 成交：滑点方向（多头开仓向上、平仓向下） | `tests/test_sim_broker.py::test_slip_direction` |
| 成交：封板方向开仓放弃、止损/平仓顺延并计入跳空统计 | `tests/test_sim_broker.py::test_limit_lock_entry_and_stop`、`tests/test_engine.py::test_entry_bar_stop_checked_in_engine` |
| 成交：节前处理按当日最后一根收盘价 ∓ `slip_exit_ticks` | `tests/test_sim_broker.py::test_holiday_exit_price_at_close` |
| 成交：§4.5 第 12 条报价新鲜度/盘口价差视为通过，涨跌停距离按 §4.2 口径 | `tests/test_engine.py::test_risk_reject_matches_live_rules`（facts 里 `spread_ticks=None`、`limit_distance_atr` 按真实价计算） |
| 换月：日终用具体合约日线 `close_oi` 生成 `RollPlan`，日盘第二根开盘执行 | `tests/test_engine.py::test_roll_isomorphic_with_roll_plan`、`tests/test_roll.py::test_roll_plan_requires_two_confirm_days` |
| 换月：两腿各计手续费，旧腿按 §7.2 平今判定 | `tests/test_engine.py::test_roll_isomorphic_with_roll_plan`（4 腿手续费 4×1.2）、`tests/test_sim_broker.py::test_close_today_by_trading_day` |
| 换月：止损迁移 `stop_new = stop_old + (fill_new − fill_old)` | `tests/test_engine.py::test_roll_isomorphic_with_roll_plan`（entry_price 平移）、`tests/test_stops.py`（`on_roll_filled`） |
| 换月：新腿风控复核失败或封板 → 只平不开 `ROLL_ABORT` | `tests/test_engine.py::test_roll_isomorphic_with_roll_plan`（正常路径）+ `cta/broker/sim.py` 的 ROLL_ABORT 分支（`test_limit_lock_entry_and_stop` 覆盖封板开仓放弃） |
| 资金：保证金 = 真实价 × 乘数 × 费率 × markup，风控拒绝与实盘一致 | `tests/test_engine.py::test_risk_reject_matches_live_rules`、`tests/test_risk.py::*` |
| 资金：交易池逐日按当时数据重算、作用于下一交易日 | `tests/test_engine.py::test_pool_point_in_time`、`tests/test_universe.py::*` |
| 资金：每月第一个交易日入金 1,000 元、按净值单位记账 | `tests/test_engine.py::test_deposit_keeps_nav_continuous`、`tests/test_guard.py`（净值单位） |
| §7.2 三种情景、按手/按额、平今、roundtrip 取最坏、缺失回退标注 | `tests/test_costs.py`（11 个用例） |
| §7.3 指标手算与 metrics.json 结构 | `tests/test_metrics.py::test_max_drawdown_and_duration`、`test_cagr_compounds_by_trading_days`、`test_sharpe_annualises_sqrt_252`、`test_trade_statistics_hand_values` |
| §7.4 第 2 条：折区间、步长、样本外不重叠、不越过结束日 | `tests/test_walkforward.py::test_fold_boundaries_and_step`、`test_outer_folds_do_not_overlap`、`tests/test_run_guard.py::test_walkforward_never_reads_beyond_fold_bounds` |
| §7.4 第 3 条：扰动 ±20%、整数取整至少变 1 | `tests/test_walkforward.py::test_perturb_rounding_rules`、`test_sensitivity_and_scale_pick` |
| §7.4 第 6 条：trend_share 与趋势年/震荡年 | `tests/test_walkforward.py::test_trend_share_and_year_classification` |
| §7.4 第 7 条：固定种子可复现、块长均值 10、取更差者 | `tests/test_montecarlo.py::test_fixed_seed_reproducible`、`test_block_length_distribution_mean`、`test_worse_of_two_methods_decides` |
| §7.4 第 8 条：kind / trials 映射与确定性 | `tests/test_run_guard.py::test_kind_and_trials_mapping`、`tests/test_engine.py::test_determinism_two_runs_identical` |
| §7.4 第 10 条：留出集一次性保护 | `tests/test_run_guard.py::test_holdout_guards` |
| 续跑：已完成的 fold 直接复用 | `tests/test_walkforward.py::test_fold_continuation_reuses_finished_folds` |


## 任务3 机械复核（2026-12-01）

| 命令 | 结果 |
| --- | --- |
| `scripts/guard_run.py --timeout 900 -- .venv/Scripts/python.exe -m pytest tests -q` | `310 passed in 26.69s`（exit 0） |
| `.venv/Scripts/python.exe scripts/check_rules.py` | `违规 0 条，警告 0 条`（exit 0） |
| `.venv/Scripts/python.exe scripts/verify_progress.py` | `V1–V18 全 PASS，FAILURES 0`（exit 0） |

### 验收（c1–c6）

| 项 | 结论 | 证据 |
| --- | --- | --- |
| c1 pytest 全绿 + check_rules | pass | 见上表 |
| c2 §7.1 每条规则有对应测试 | pass | 上方「任务3 对照表」 |
| c3 真实复权数据上哑策略 wf（基准成本、`--round diag`） | pass | `runs/diag/normal-diagnostic-20261201-233705/`：4 折（`folds/fold_0..3.json`）、`metrics.json`、`trades.csv`、`equity.csv`、`config_snapshot/`、`meta.json`（kind=diagnostic、trials=0、data_end=20260529） |
| c4 同一配置连续运行两次 metrics 完全一致 | pass | `runs/diag/normal-diagnostic-20261201-233926` 与 `...-233955`：`metrics.json` SHA256 同为 `64259e31…`，`trades.csv`/`equity.csv` 亦逐字节一致 |
| c5 verify_tq 在凭据可用时运行一次 | pass（范围见下） | `progress/probe/verify_tq_20261201.json`：status=`executed`，窗口 20260201–20260529，c/m 各 519 根 1H，信号数 59/62，`signal_match`=1.0 |
| c6 留出集保护 + `meta.data_end ≤ research_end` | pass | `tests/test_run_guard.py`（holdout 三道守卫）、c3 的 `meta.json` 中 `data_end=20260529` = `ledger.data.research_end` |

c3 运行说明：`--strategy-module tests.fixtures.dummy_strategy`（哑策略），**仅验证引擎，不代表任何策略表现**
（PF 0.28、63 笔、最大回撤 14.6%）。c5 范围说明：TqBacktest 侧只做行情与信号时序比较（同一具体合约的
519 根 1H 两侧逐根一致、入场信号完全相同）；TqSim 委托撮合对比依赖 `cta/broker/tq.py`（任务 5 交付），
本项不声称已覆盖柜台撮合。

## 任务3 缺陷记录

- **D-10 CLOSED**：`StrategyContext.position` 把已平仓的 `PositionState`（phase=CLOSED）继续返回给策略，
  哑策略因此认为一直持仓、平仓后不再入场（真实数据 5 年仅 2 笔）。复现：`tests/test_engine.py::test_reentry_after_close`。
  修复：只在 `OPEN_PHASES` 内返回持仓；提交 `3653293`。
- **D-11 CLOSED**：`backtest/verify_tq.py` 首次运行取「最近 3 个月」= 2026-09-01–2026-12-01，落在留出集内，
  违反设计 §7.4 第 1 条（研究期不得查看留出集表现）。复现：首次运行的 JSON 窗口字段。
  修复：窗口以上限 `ledger.data.research_end` 截断（`_research_end()` + `end_cap`），并改为与同一具体合约
  的真实 1H 对比（快照 vs 天勤回放）；修复后窗口 20260201–20260529、`signal_match`=1.0。
- **D-12 CLOSED**：换月旧腿只按「当前主力合约」取 K 线，旧合约那一根不在 `bars` 里，旧腿永不成交，
  持仓卡在 `ROLLING`。复现：`tests/test_engine.py::test_roll_isomorphic_with_roll_plan`（修复前无成交）。
  修复：撮合前为所有排队意图补齐各自合约的 K 线与涨跌停价；提交 `3653293`。
- **D-13 CLOSED**：`contracts.json` 的 `expire_datetime` 是 Unix 秒时间戳（如 `1579071600.0`），
  `_day_of` 当作 YYYYMMDD 解析 → `ValueError: month must be in 1..12`（后台作业 wf_diag 因此失败）。
  复现：`logs/jobs/wf_diag.log` 末尾。修复：`_day_of` 支持纳秒/毫秒/秒时间戳与日期字符串（北京时间）。
- **D-14 CLOSED**：`pick_scale` 在只比较一个尺度且该尺度 Calmar 缺失时回退到 `conservative`（并非实际运行过的尺度）。
  复现：`--scale normal` 的 wf 运行 `meta.fold_scales` 出现 `conservative`。修复：只在已比较尺度中选择、
  缺失视为最差、全部缺失回退 `normal`；`tests/test_walkforward.py::test_sensitivity_and_scale_pick` 覆盖。
- **D-15 CLOSED**：`_compute_roll_block`（§4.5 第 13 条）用「其余合约最大 `close_oi`」近似，几乎每天都判为换月窗口，
  导致真实数据 5 年只有 2 笔交易。修复：改为按换月表判定——下一张换月记录在 5 个交易日内且新主力前一日
  `close_oi` ≥ 0.8 × 旧主力时才阻断开仓；修复后同配置 85 笔。

## 2026-12-02 R-A 实现与复核（策略 A + 接口小改）

### D-01（CLOSED）Walk-Forward 试验计数按折累乘

- 现象：`backtest/walkforward.py` 在折循环内 `trials += len(scales)`，4 折 × 3 尺度 → `meta.trials = 12`；
  设计 §7.4 第 2 条与 4 号指令二.3 规定「一次 `--scale auto` 的 WF 计 3 次试验」。
- 证据：`runs/R-A/auto-wf-20261202-071943/meta.json` 的 `trials = 12`（4 折）。
- 复现测试：`tests/test_walkforward.py::test_trials_counted_once_per_run`（3 折 × 3 尺度 → 期望 3）。
- 修复：整次运行结束计一次 `trials = len(scales)`（提交 8a36296）。
- 影响：只影响试验计数，不改变任何收益/风险数字；R-A 以修复后重跑的结果为准，首跑目录保留为证据
  但不进入 ledger 与试验计数（其 `metrics.json` 与重跑逐项一致），正式运行计 3 次试验。

### D-02（CLOSED）verify_progress V4 与 V16 对 `data_end` 的日期格式口径不一致

- 现象：V4 用字符串比较 `data_end` 与 `research_end`，`"20260529" > "2026-05-29"` 恒为真；V16 又要求
  ledger 的 `data_end` 与 `meta.json` 的整数一致，两者无法同时满足。
- 修复：`scripts/verify_progress.py` 增加 `_norm_day()`，V4 与 V16 均按 YYYYMMDD 整数比较（提交随本次复核）。
- 验证：真实 ledger（R-A 正式 run）下 V1–V18 全 PASS。


### 机械复核（本次改动：策略 A、`StrategyContext.price_tick`、WF 试验计数）

| 命令 | 结果 |
| --- | --- |
| `python -m pytest tests -q`（PYTHONUTF8=1，经 guard_run） | `334 passed`（32.8 s） |
| `python scripts/check_rules.py` | 违规 0 条，警告 0 条 |
| `python scripts/verify_progress.py` | V1–V18 全部 PASS，FAILURES 0 |

环境备注：未设 `PYTHONUTF8=1` 时 `tests/test_verify_progress.py::test_all_pass` 会因子进程 stdout
用 GBK 编码而解码失败（`UnicodeDecodeError`），属于环境问题（规则页第六节第 1 条要求设置该变量），非代码缺陷。

### 设计一致性抽查（策略 A，设计 §5.3）

| 项目 | 检查 |
| --- | --- |
| 波动率闸门 | `ATR(20) ≥ k_atr × SMA(ATR, atr_sma_len=100)`，ATR 取信号周期（H4 尺度用 H4 ATR） |
| 通道 | `donchian` 窗口 `[t−N … t−1]`（shift(1)，不含当前 K 线） |
| 突破与量能 | `close ≥ upper + δ×ATR`、`vol_ratio ≥ m_vol`；H4 尺度用 H4 时段槽位量能 |
| 持仓确认 | `ΔOI` 跨换月即不通过；同合约样本 < 20 记 NaN → 不通过 |
| 止损 | 只给 `stop_raw = max(ref − 2×ATR, mid)`，夹逼与跳取整由 `size_stop_dist`（§4.6）执行 |
| score | `min(1, 突破幅度/ATR)×0.5 + min(1, vol_ratio/2)×0.5` |
| 冷却 | 退出后需 `close < upper`（多）/`close > lower`（空）才可再武装 |
| 参数来源 | 全部来自 `config/strategies.toml` 三档表，无逐品种参数 |

### TqSdk 口径（K1–K16）

本次改动不涉及新的 TqSdk 调用；策略只消费只读上下文（复权已结算 K 线、ATR、Regime、量能、tick），
`check_rules` 的 R1–R16 全部通过（无禁用接口、无 while 内订阅、无 `iloc[-1]`/前视写法）。

### 接口小改（DC-09）

`StrategyContext` 增加 `price_tick(product)`：止损距离取整需要最小变动价位；回测由
`BacktestEngine.price_tick_value` 实现，实盘上下文留给任务 5。设计 §2.6、§3.5 相关描述同步更新。

## 2026-12-02（会话 3）R-A 诊断与 D-16

### D-16（CLOSED）Walk-Forward 拼接净值的折界重置与定投口径错误

- 现象：`backtest/walkforward.py::stitch_equity` 把每折样本外净值按「折首归一」后直接首尾相接，折界处净值从
  折末值跳回 1.0（R-A 正式运行实测 20240830 的 1.1613 → 20240902 的 1.0，20250228 的 1.1613 → 20250303 的 1.0，
  20250829 的 1.1055 → 20250901 的 1.0），使拼接曲线的最大回撤、CAGR、Sharpe、Calmar 全部失真；
  同时 `nav = equity / 折首权益` 把每月定投 1,000 元当作收益，进一步高估净值。
- 证据：`runs/R-A/auto-wf-20261202-073343/equity.csv` 的折界行；`metrics.summary.max_dd = 0.1389` 恰为折界跳空值。
- 复现测试：`tests/test_walkforward.py::test_stitched_nav_compounds_across_folds`、
  `test_stitched_nav_uses_unit_nav_ignoring_deposits`（新增，修复前失败）。
- 修复：折内使用引擎的单位净值 `nav`（已按定投单位记账），折间以折末净值作为增长因子复利；峰谷与回撤按拼接后
  净值重算。提交 `9859643`。
- 影响：R-A 正式运行 `auto-wf-20261202-073343` 的派生指标（max_dd/cagr/sharpe/calmar/蒙特卡洛用权益）作废，
  `runs[].void = "D-16"`，重跑后的运行为准；PF、盈亏比、胜率、笔数不受影响（均按成交明细计算）。
  参数平原、压力/极端成本诊断同样依赖 Calmar，故诊断作业 `r_a_diag` 已中止并按修复后代码重跑。


### 机械复核（D-16 与 R-A 重跑、诊断汇总工具）

| 命令 | 结果 |
| --- | --- |
| `python -m pytest tests -q`（PYTHONUTF8=1，经 guard_run 900 s） | `336 passed`（31.1 s；新增 2 个拼接净值用例） |
| `python scripts/check_rules.py` | 违规 0 条，警告 0 条 |
| `python scripts/verify_progress.py` | V1–V18 全部 PASS，FAILURES 0 |

设计一致性：`stitch_equity` 恢复「拼接全部样本外区间评估」的复利含义（设计 §7.4 第 2 条），
折内净值改用引擎按定投单位记账的 `nav`（规则页 C1）；重跑运行的 PF/盈亏比/胜率/笔数与作废运行逐项一致
（`0.3796 / 0.4880 / 0.4375 / 16`），仅派生指标变化，符合缺陷只影响聚合口径的判断。

TqSdk 口径：本轮改动不涉及 TqSdk 调用；TqBacktest 交叉验证按 K9/K11 用 `TqSim + TqBacktest`
（三个 CPU 品种、12 个月、`wait_update` 免 deadline 有规则页允许的例外标记），结果
`progress/probe/verify_tq_R-A_20261202.json`：signal_match 0.9945（FG 0.9861、SA 1.0、MA 1.0），
scope = kline_and_signal；成交级偏差需任务 5 的 `cta/broker/tq.py`，本项不冒充。

数字核对：重跑数字来自 `runs/R-A/auto-wf-20261202-184700/metrics.json` 与 `meta.json`；
作废运行数字保留在 `runs/R-A/auto-wf-20261202-073343/`。


### R-A 结果复核（failed）

- 设计一致性：门槛取值逐条对照设计 §7.5「单策略（趋势类 A/B/C）」与 §7.4 第 4~7 条；判定为 failed
  （压力 PF 0.323 < 1.3、盈亏比 0.488 < 2.0、笔数 16 < 100），未调参补救，未设变体（失败原因不属品种/周期）。
- 诊断数字均来自 `runs/R-A/selected-diagnostic-*`（11 项）与 `progress/probe/R-A_diag_20261202.json`；
  跨品种 0/3 一致、跨环境最大回撤 6.61%/1.43%（≤25%）、参数平原公式下降 5.58%（基准 Calmar 为负，仅记录）、
  极端成本 PF 0.244（< 1.0）、固定全池 PF 0.475（20 笔）。
- TqSdk 口径：TqBacktest 交叉验证仅覆盖数据与信号时序（`scope=kline_and_signal`，signal_match 0.9945），
  未宣称成交级偏差；成交级比较留待任务 5 的 `cta/broker/tq.py`。
- 试验计数：R-A 共 6 次（作废首跑 3 + 重跑 3），`trials_used = 6/40`。

### D-17 CLOSED：策略 B 入场计数在 Regime 经 FLAT 中断时未清零（2026-12-02）

- 复现：`tests/test_strategy_b.py::test_entries_reset_when_regime_leaves_trend`。
  修复前（`git stash push -- cta/strategies/b_pullback.py` 后运行）：`1 failed`，
  `AssertionError: assert 1 == 0`（`entries=1`、`trend='UP'`）。
- 缺陷：`cta/strategies/b_pullback.py` 把「`Regime` 变化 → 入场计数清零」放在 `machine.state == GATED`
  早退之后。日线 `UP → FLAT` 时提前 return，计数未清零；再回到 `UP` 时 `trend` 仍为 `UP`，
  整段趋势的 `max_entries` 上限跨多次 FLAT 中断累计，少于设计 §5.4 第 6 条要求的入场次数。
- 修复：把清零移到 GATED 判断之前，提交随本次修复（修复后 `8 passed`，全量 `338 passed`）。
  影响范围：仅策略 B（策略 A/D 无每段趋势计数），R-A 判定不受影响。

### D-18 CLOSED：`--scale selected` 时参数扰动作用到错误尺度块，参数平原诊断失效（2026-12-02）

- 证据（原始输出）：`runs/R-B/selected-diagnostic-20261202-19*` 的 6 个扰动运行（θ / p_atr / W 各 ±20%）
  与基准运行的 `metrics.json` 全部 25 笔、PF 0.9533、Calmar −0.0103 逐位相同；R-A 亦有多项扰动与基准相同。
- 原因：`backtest/run.py::main` 在 `--scale selected` 时把扰动尺度取为「配置默认尺度」（B/A 均为 `normal`），
  而该运行实际使用 `--fold-scales-from` 的逐折尺度（R-B：conservative/aggressive/conservative/conservative），
  被扰动的 `normal` 块根本没被使用 → 扰动完全无效（设计 §7.4 第 2、4 条要求诊断沿用同一组逐折尺度）。
- 复现：新增 `tests/test_run_guard.py::test_perturbation_scales_cover_all_when_scale_not_fixed`
  与 `test_perturb_config_changes_every_used_scale_block`；修复前 `perturbation_scales` 不存在，
  旧逻辑对 `selected` 只返回配置默认尺度，两个测试在旧逻辑下分别失败（前者无该函数、后者仅 `normal` 块变化）。
- 修复：新增 `perturbation_scales()`，`auto`/`selected` 时对三档同名参数同时施加同一 **相对** ±20% 扰动；
  固定尺度仍只扰该档。commit 见本次修复提交。
- 影响范围：R-A、R-B 的参数平原数字均需重跑诊断（`kind=diagnostic`，不计试验）；两者判定均由主门槛
  （PF、盈亏比、笔数）决定，不受参数平原影响，故研究判定不作废。
- 后续处理：R-B 的 9 个诊断已全部在修复后重跑（`runs/R-B/*-diagnostic-*`）；R-A 的 8 个参数扰动诊断
  于同一日重跑并替换旧运行，`progress/probe/R-A_diag_20261202.json` 已重算——参数平原由「5.58% 仅记录」
  更正为「最大 30.47%（k_atr=+0.2，Calmar −0.407 → −0.531，4 笔）不通过」，R-A.md 已同步更正；
  压力/极端成本与固定全池对照不受影响，沿用原运行。R-A 判定 failed 不变。

## 会话复核（2026-12-02，R-B / R-C / D-17 / D-18）

| 命令 | 结果 |
| --- | --- |
| `scripts/guard_run.py --timeout 900 -- .venv/Scripts/python.exe -m pytest tests -q` | `348 passed in 35.41s`（exit 0） |
| `.venv/Scripts/python.exe scripts/check_rules.py` | `违规 0 条，警告 0 条`（exit 0） |
| `.venv/Scripts/python.exe scripts/verify_progress.py` | `V1–V18 全 PASS，FAILURES 0`（exit 0） |

- 缺陷：D-17（策略 B 入场计数跨 FLAT 未清零，5121438）、D-18（`--scale selected` 扰动作用错块，d3fdc53），均 CLOSED；
  另记一条环境性缺陷说明：会话内 `taskkill` 连带终止终端后丢失 `PYTHONUTF8/PYTHONIOENCODING`，
  导致 28 个「子进程 stdout 解码」测试失败（非代码缺陷，重设环境变量后全绿），未计入 D 编号。
- 设计一致性：R-B 三档参数逐字核对 `config/strategies.toml` 与 R-B.md 一致；R-C 的 `q/L/regime/theta/T`
  与模块级 `boll_len/boll_k/bbw_rank_len/trigger_atr/m_vol/invalid_q_add` 逐项一致；
  R-C 触发判定改为「先用本根之前的箱体判定，再把本根并入箱体」，避免突破根抬高自身箱体（设计 §5.5 第 2、5 条）。
- TqSdk 口径：本轮未改动任何 TqSdk 调用；WF、诊断与结论全部来自本地快照（`data/raw/20261201`），
  `data_end = 20260529`，未触碰留出集（`holdout.used = false`）。TqBacktest 复核因会话起始于 K12 运维时段未执行，
  R-B/R-C 均如实记 `not_executed`。
- 数字核对：R-B 与 R-C 结果表的每个数字均可在 `runs/R-B/auto-wf-20261202-192905`、`runs/R-C/auto-wf-20261202-201416`
  与 `progress/probe/R-{B,C}_diag_20261202.json` 中找到；R-A 参数平原数字来自重跑后的 8 个扰动运行。
- 研究判定：R-A（failed，不受 D-18 影响）、R-B（failed）、R-C（failed）；未作废任何已作出的判定
  （D-17 在 R-B 正式运行之前修复，D-18 只影响诊断数字且两个轮次均由主门槛判 failed）。
## 2026-12-02 R-D 实现与缺陷（D-19 / D-20 / D-21）

### D-19 CLOSED：策略 D 的 ARMED 经过根数按滑窗内下标计算，回测中永不触发（2026-12-02）

- 现象：R-D 预登记前的信号频率测算（2022-03-03 ~ 2024-02-29，c/m/RM/v）得到 0 个 ENTRY。
- 复现：临时探针统计同一区间四品种共 13,176 根 1H，闸门通过 3,295 根、带内超卖/超买 49 根；
  `scripts/signal_frequency.py` 仍输出 0 个信号。定位到 `on_bar` 用 `index = len(frame) - 1`（滑窗内下标）
  记录 `armed_index`，而回测上下文返回固定 300 根的滑窗，`index` 恒为 299 → `elapsed` 恒为 0，
  ARMED 永不进入 TRIGGERED（设计 §5.6 第 3 条的 t+1…t+3 窗口失效）。单元测试样本 < 300 根，未暴露。
- 测试：`tests/test_strategy_d.py::test_sliding_window_counts_bars_since_armed`（340 根噪声 + 超卖 + 回带内，
  修复前 `assert [] == [1]` 失败，修复后通过）。
- 修复：`cta/strategies/d_meanrev.py` 改为按品种维护 `bar_seq`（每根 K 线 +1）与 `armed_seq`，
  `elapsed = bar_seq − armed_seq`，并同步 `snapshot/restore`；提交 `87ad6ff`。
- 影响：信号逻辑此前从未在回测中触发过，R-D 尚未预登记与运行，无需作废任何研究判定。

### D-20 CLOSED：`--perturb rsi_long` 未联动空头阈值（2026-12-02）

- 设计 §7.4 第 3 条规定 D 的可调参数为 σ、RSI 多头阈值（空头阈值联动 = 100 − 多头阈值）、`adx_max`。
- 现象：`backtest/run.py::perturb_config` 只改被点名的键，扰动 `rsi_long` 后 `rsi_short` 保持原值，
  参数平原诊断会跑出与设计不一致的参数组合（例如 30/75）。
- 测试：`tests/test_run_guard.py::test_perturb_config_keeps_d_rsi_linkage`（+20% → 30/70，−20% → 20/80，
  σ 不受影响），修复前失败、修复后通过。
- 修复：`perturb_config` 在策略 D 且参数为 `rsi_long` 时同步 `rsi_short = 100 − rsi_long`；提交 `87ad6ff`。
- 影响：R-A/R-B/R-C 的扰动对象不含 RSI，历史诊断数字不受影响；R-D 在预登记前修复。

### D-21 CLOSED：策略 B / D 缺少平移不变性测试（2026-12-02）

- 4 号指令第 1 步要求每个策略有「复权 OHLC 整体加常数后信号序列逐条相同」的测试；A、C 已有，
  B、D 只有截断不变性测试。
- 处理：补 `tests/test_strategy_b.py::test_shift_invariance` 与 `tests/test_strategy_d.py::test_shift_invariance`
  （OHLC +50：信号时间/方向相同，止损价 +50，score 不变），两个测试在现有实现上直接通过，
  说明 B 的信号逻辑本身不存在平移依赖，**R-B 已作出的 failed 判定不改变**（无代码改动，无需重跑）；
  D 的平移测试同时补齐 R-D 的验收要求。提交 `87ad6ff`。






## R-D 机械复核与设计一致性（2026-12-02）

| 命令 | 结果 |
| --- | --- |
| `scripts/guard_run.py --timeout 900 -- .venv/Scripts/python.exe -m pytest tests -q` | `354 passed in 36.04s`（exit 0） |
| `.venv/Scripts/python.exe scripts/check_rules.py` | `违规 0 条，警告 0 条`（exit 0） |
| `.venv/Scripts/python.exe scripts/verify_progress.py` | `V1–V18 全 PASS，FAILURES 0`（exit 0） |

- 环境性失败说明（不计 D 编号）：本会话首轮 pytest 出现 28 个 `proc.stdout=None`。已复现根因：
  未设置 `PYTHONIOENCODING=utf-8` 时，子脚本按 GBK 输出、测试按 UTF-8 解码，reader 线程
  `UnicodeDecodeError` 使 `CompletedProcess.stdout=None`；设置环境变量后同一命令连续 3 次 348 passed、
  修复后 354 passed。属工具环境问题，不是代码缺陷（与上一会话记录一致）。
- 设计一致性：R-D.md 的三档参数逐字对照 `config/strategies.toml`（sigma 2.5/2.2/2.0、RSI 20/25/30 与
  80/75/70、adx_max 18/20/22、T 12/18/24；模块级 boll_len=20、rsi_len=14、theta=0.4、trigger_bars=3、
  stop_buffer_atr=0.25、tp_r=1.2、adx_exit_add=5）；判定门槛照抄设计 §7.5 的 D 行与 §7.4 第 4–7 条；
  「组合贡献」按预登记在无趋势组合基准时记为未满足，未放宽任何门槛；C1–C8 不可变约束未被修改（V11 PASS）。
- TqSdk 口径：本轮未改 TqSdk 调用代码（改动为策略状态机、扰动联动与测试）。联网前 `net_preflight`
  返回 `ok (quote)`；TqBacktest 交叉验证在 c、m 两品种、12 个月窗口（20250501–20260529）执行，
  `signal_match = 1.0`，未读取留出集（`data_end = 20260529`，`holdout` 未参与任何运行）。
- 数字核对：R-D 表中的每个数字来自 `runs/R-D/auto-wf-20261202-221323/metrics.json`、
  `runs/R-D/selected-diagnostic-*/metrics.json`、`progress/probe/R-D_diag_20261202.json` 与
  `progress/probe/verify_tq_R-D_20261202.json`；`ledger.metrics` 与 `metrics.json` 一致（V3 PASS）。
- 研究判定：R-D 为 failed；D-19 在预登记前修复，R-D 唯一正式运行在修复后，未作废任何 run；
  R-A/R-B/R-C 的判定不受 D-20（RSI 联动，只影响未来 D 诊断）与 D-21（补测试，无代码改动）影响。
  按 4 号指令第四节，无 passed/conditional 策略 → R-P 与 R-H 记 exhausted；按第七节写
  `progress/CONCLUSION.md`，stage = closed。


## 2026-12-02 D-22：Walk-Forward 预热与 Regime 缺失口径

### D-22（CLOSED）WF 每折未保留折前预热历史 / Regime 缺失被记为 FLAT

- 现象：`Strategy.warmup_bars()`（A/B/C/D 均为 `{"1h": 300, "1d": 120}`）在引擎与
  `backtest.run` 中从未被调用；`BacktestEngine._prepare` 直接执行
  `frame[frame["trading_day"] >= data_start]`，把折起点之前的全部历史截掉，再用截断后的数据
  计算 ATR、BBW、ADX 与日线 Regime。Walk-Forward 的每个样本内/样本外折都受影响。
- 证据：折起点后指标首次可用所需交易日（全部品种、四个折一致）：日线 Regime（EMA60+ATR20+slope）
  **59 个交易日**、ADX(14) **27 个**、1H ATR(20)+SMA(100) **16–17 个**、BBW 250 根分位 **38 个**。
  一个 6 个月折只有 116–125 个交易日；首笔成交日期与预热长度吻合：B 四折 61–73 个交易日，
  C 39–40 个（保守折 0 笔），D 41/78/64 个，A 15/25 个。
- 次生偏差：`cta/regime.py::regime_labels` 把缺失值记为 `FLAT`。`same`/`UP`/`DOWN` 在预热期被挡住，
  但 `not_against`（A/C 正常档）把缺失当 FLAT 放行，D 的 `FLAT` 闸门在 ADX 可用后也会误开仓。
  实测 A fold3 首笔在第 25 个交易日、C fold1 首笔在第 40 个、D fold1 首笔在第 41 个，均落在
  Regime 尚未形成的窗口内，这些交易是在日线过滤被静默关闭/误判的状态下开的。
- 修复（提交 `3ec3905`）：`_prepare` 保留完整历史到 `_frames` 供指标/Regime 使用，只把
  `trading_day >= data_start` 的 K 线放入 `_timeline`；净值、定投、交易仍从折起点开始。
  `regime_labels` 缺失值返回 `None`；`regime_value` 缺省返回 `None`；A/C 的 `not_against` 与 `same`
  在没有有效 `UP/DOWN/FLAT` 时一律拒绝，`off` 不受影响；B/D 的 `str(None)` 改为空标签并保持 GATED。
- 回归测试：`tests/test_engine.py::test_data_start_keeps_warmup_history`（折前历史保留、事件/净值从折起点开始、
  折首 ATR 有限）、`tests/test_regime.py::test_missing_history_is_none_not_flat`、
  `tests/test_strategy_a.py` 与 `tests/test_strategy_c.py` 的 `test_not_against_rejects_missing_regime`。
  修复前这些用例会失败；修复后 `pytest tests -q` **358 passed**，`scripts/check_rules.py` **违规 0、警告 0**。
- 影响：四轮旧正式运行全部作废（`void = "D-22"`）：R-A `auto-wf-20261202-184700`、
  R-B `auto-wf-20261202-192905`、R-C `auto-wf-20261202-201416`、R-D `auto-wf-20261202-221323`；
  R-A 早先的 `auto-wf-20261202-073343` 仍记 D-16。作废 run 的试验次数保留，新增 12 次重跑试验，
  `trials_used = 27 / 40`。
- 重跑（同一预登记参数/门槛，基准成本）：R-A `auto-wf-20261202-231700`（7 笔、PF 0.156）、
  R-B `auto-wf-20261202-232414`（47 笔、PF 0.553）、R-C `auto-wf-20261202-233032`（34 笔、PF 0.371）、
  R-D `auto-wf-20261202-234053`（25 笔、PF 0.277）。四轮仍全部 failed；R-C 旧「基准 PF 1.2441、
  最接近通过」不再成立。压力/极端成本、参数平原、跨环境与固定全池诊断未重跑，旧诊断依赖已作废的
  无预热样本外曲线，不再作为判定依据。
- 机械复核：`pytest tests -q` 358 passed；`scripts/check_rules.py` 违规 0、警告 0；
  `scripts/verify_progress.py` V1–V18 全 PASS（ledger/STATUS/CONCLUSION 更新后执行）。


## D-GEN1 第一代预热缺陷（CLOSED，由第二代设计修复）

- 状态：CLOSED（由 M-升级 第 3 步归档时登记；修复落在第二代设计 §7.1 预热与样本边界、规则页 Q2、check_rules R18、任务 3 c7，实现尚未开始）。
- 现象：Walk-Forward 每折六个月中前约三个月不交易（`runs/R-A/auto-wf-20261202-073343` 的折内覆盖率为证）。
- 根因：设计未区分 `history_start` 与 `trade_start`，回测按折起点截断指标输入；EMA60 日线 + 5 日斜率需约 65 个交易日预热。
- 修复：设计 05 §7.1"预热与样本边界"、02-risk §4.2 规则 10（预热）、check_rules R18、任务 3 c7（test_warmup_boundary）。
- 影响：第一代全部研究运行作废（`void = "GEN1"`，见 `research.archive[0]`），试验次数保留（`trials_used = 27`）。


## 2026-12-03 M-升级到第二代 复核

- 机械复核（实跑）：`pytest tests -q` 经 guard_run 900 秒 → **370 passed**；`scripts/check_rules.py` → 违规 0、PENDING 3（R18）、警告 0，退出码 0；
  `scripts/verify_progress.py` → V1~V23 中 V21 输出 PENDING，FAILURES 0，退出码 0。`ledger.last_green_commit = fb88263`。
- 设计一致性：任务与检查项编号按 plan/1 六、plan/2 六、plan/3 六、plan/4 二、plan/5 二；ledger 结构与 plan/S 第 5 步第 2 条逐字段一致
  （`date_format`、`migration`、`audit`、`data.snapshot_dirs/research_start/holdout_min_start/holdout_retry_after`、`shadow` 新增 5 字段）；
  配置数值未改动（本次不改 config/ 与 cta/），第四节不可变约束未触及。
- TqSdk 口径（K1~K16）：本次只改自检脚本、测试与进度文档，未改任何 TqSdk 调用代码；check_rules 全量扫描通过（R1~R18）。
- 量化口径（Q1、Q2）：V19（gen=2）、V20（sanity 与 ledger 一致）、R18（不得按 trade_start 截断输入）已落地；P 条目中 P1/P2/P12（换代）、
  P3/P4（留出集一次性）由 V14/R-H 前置条件保证；本次未运行回测，无 sanity.json 需核对。
- 数字核对：`trials_used = 27` 来自 `research.archive[0]` 9 个 run 的 trials 之和（3×3+3×2+3×2+3×2），V2 实跑通过；
  `trial_budget = 100` 为 `max(100, 40)`；可用试验数 `100 − 7 − 27 = 66` ≥ 8 轮 × 3 = 24。
- 无新增缺陷；无设计变更；未作废任何第二代判定（第一代运行按设计作废为 GEN1，属迁移规定动作，不计入当前判定）。
- 留出集处理说明：第一代 `holdout.used = true` 但 R-H 从未运行（0 次试验、无 runs/R-H、CONCLUSION 明确"从未读取"），
  按分支 1 保留原区间并解除关闭锁；证据与判断写入 `progress/migration_gen2.md` 第 4 步。


## 2026-12-03 任务1 c8 第二代配置与模型 复核

- 机械复核（本次会话实跑）：
  - `pytest tests -q`（经 guard_run 900 秒）→ **301 passed、59 xfailed、23 xpassed**，退出码 0；59 项 xfail 为 M 第 6 步第 3 条登记的后续任务改写项。

## 2026-12-04 任务2 c5~c9（第二代）机械复核

- `pytest tests -q`（经 guard_run，900 秒）：**379 passed / 28 xfailed / 7 xpassed**；28 项 xfailed 全部是
  `migration.pending_checks` 中 owner_task = "3" 的项（R18 与任务 3 的成本 / 引擎 / 撮合测试），允许；
  owner_task = "2" 的 31 项已从 `migration.pending_checks` 移除。
- `scripts/check_rules.py`：违规 0 条，PENDING 3 条（R18，owner 任务 3），警告 0 条。
- `scripts/verify_progress.py`：V1~V23 全 PASS，FAILURES 0（V23 pending_checks 29 项合规）。
- 无新缺陷、无设计变更、未作废研究判定、本项无回测运行（无 sanity）。

## 任务2 对照表（第二代，设计条目 → 测试函数）

| 设计条目 | 测试函数 |
| --- | --- |
| §4.2 规则 2 单手保证金安全线 L = per_lot_margin_pct × E_ref | `test_universe.py::test_rule2_proportional_safety_line_excludes`、`test_rule2_equity_ref_scales_safety_line` |
| §4.2 规则 2 滞回（在池 1.15L、连续 pool_exit_days 日出池） | `test_universe.py::test_rule2_hysteresis_in_pool_keeps_and_exits_after_two_days`、`test_universe_filter_effective_day_status_and_hysteresis` |
| §4.2 规则 4 `pool_feasible_ratio × R_max`（点数×乘数+手续费） | `test_universe.py::test_rule4_feasibility_units_points_times_multiplier_plus_fee` |
| §4.2 规则 6 封板容差 2 跳 | `test_universe.py::test_is_limit_locked_two_tick_tolerance`、`test_rule6_limit_lock_excludes_and_countdown` |
| §4.2 规则 9 账户权限 / 规则 10 预热 | `test_universe.py::test_rule9_permission`、`test_rule10_warmup_excludes` |
| §4.2 保证金来源（回测真实价、quote.margin 回退与 +1%） | `test_universe.py::test_backtest_margin_uses_real_price_not_adjusted`、`test_quote_margin_source_and_fallback` |
| §4.3 板块 / 簇限额与相关对两两限制（不传递） | `test_universe.py::test_group_limits_cluster_sector_and_pairs`、`test_correlation_pairs_not_transitive` |
| §4.4 E_ref = min(当日, 近 N 日均值)、入金不跳升 | `test_guard.py::test_equity_ref_is_min_of_day_and_window_mean` |
| §4.4 档位按 E_ref | `test_risk.py::test_tier_uses_equity_ref_not_dynamic_equity` |
| §4.5 第 7 条 L、第 9 条 R_max 比例化（NORMAL / CAUTION） | `test_risk.py::test_check7_per_lot_margin_cap`、`test_check9_risk_money_cap`、`test_caution_tightens_slots_risk_and_heat` |
| §4.5 第 11 条 min_stop_ticks（ATR 下限由 clip 保证） | `test_risk.py::test_check11_stop_distance_floor`、`test_stops.py::test_clip_uses_risk_period_atr_for_h4` |
| §4.5 第 13 条次主力换月窗口（由任务 1 `next_main` 提供，facts.roll_blocked） | `test_risk.py::test_check13_and_14_roll_and_holiday` |
| §4.5 成交后 margin_over_cap（WARN，不平仓） | `test_risk.py::test_margin_over_cap_after_fill_warns_only` |
| §4.5 同批累计保证金与 Heat、CAUTION 收紧、conditional/overlay | `test_risk.py::test_batch_accumulates_margin_and_heat`、`test_conditional_and_overlay_slots` |
| §4.6 risk_period = h4 的止损距离与 ATR_r_now 更新时点 | `test_stops.py::test_h4_atr_now_updates_only_on_h4_settlement`、`test_trade_path.py::test_h4_path_uses_risk_period_atr_and_updates_on_h4_close` |
| §4.6 阶梯止损（保本前不生效、k=1 不生效、k≥2 生效、不回退、换月平移） | `test_stops.py::test_ladder_not_effective_before_breakeven`、`test_ladder_k1_not_effective_k2_moves_stop`、`test_ladder_shifts_with_roll`、`test_trade_path.py::test_ladder_path_breakeven_then_ladder_exit` |
| §4.6 时间止损 T 恒为 1H 根数、bars_held 只计有成交的 1H | `test_stops.py::test_time_stop_exits_when_mfe_stays_below_half_r`、`test_bars_held_counts_only_bars_with_volume` |
| §4.6 双重确认与 last_price 连续 3 次触发 | `test_stops.py::test_trigger_requires_book_confirmation_when_bid_valid`、`test_limit_down_nan_bid_triggers` |
| §4.7 HALT_NEW 恢复（冷却满且影子累计 > 0R）、重新武装 | `test_guard.py::test_halt_recovery_requires_positive_shadow_r`、`test_halt_rearm_no_oscillation` |
| §4.7 策略连亏降档 / 暂停 / 影子 +2R 恢复 | `test_guard.py::test_strategy_loss_demote_pause_and_shadow_resume` |
| §4.7 LOCKED 在 bt_lock_days 后复位、最大回撤统计不重置 | `test_guard.py::test_locked_resets_after_bt_lock_days_and_keeps_performance_dd`、`test_manual_reset_clears_guard_peak_but_not_performance_dd` |
| §5.13 第 5 条 priority_base = 9、并列 risk_money → margin → 品种代码字典序 | `test_portfolio.py::test_priority_base_nine_rank_formula`、`test_tie_break_is_deterministic_by_product_code` |
| §5.13 第 1~7 条（先退出后开仓、品种锁、同品种冲突、不反手、影子账本） | `test_portfolio.py::test_exits_are_emitted_before_entries_and_free_slot` 等 11 项 |
| §5.14 尺度切换只换参数不重置状态、scale_usage 记录 | `test_portfolio.py::test_scale_switch_keeps_strategy_state_and_records_usage`、`test_caution_forces_conservative_scale` |
| §4.8 七种熔断与 ORDER_RATE 只计开仓 | `test_fuse.py`（11 项，未改动，全通过） |

### 设计一致性 / TqSdk 口径 / 量化口径

- 设计一致性：配置键名与 00-overview §2.5 一致（`per_lot_margin_pct`、`pool_feasible_ratio`、`pool_margin_exit_mult`、
  `pool_exit_days`、`equity_ref_days`、`min_stop_ticks`、`bt_lock_days`、`priority_base`）；阈值未越过规则页第四节
  （V11 PASS）。`cta/universe.py`、`risk.py`、`stops.py`、`guard.py`、`fuse.py`、`portfolio.py`、`strategies/base.py` 均未 import tqsdk。
- TqSdk 口径：本项为纯逻辑，无 TqSdk 调用；`QuoteMarginSource` 只消费调用方注入的 `quote.margin`（K10 的"每手金额"口径），

## 2026-12-05 任务3 c7 预热与样本边界（第二代，修复 D-GEN1）

- 机械复核：
  - `guard_run.py --timeout 900 -- pytest tests -q`：**409 passed / 12 xpassed**（退出码 0；无 xfail、无失败）；
    xpass 全部是 test_sim_broker 的 c8 待改写项（migration.pending_checks 剩余 8 项，owner_check = c8）。
  - `check_rules.py`：违规 0 / PENDING 0 / 警告 0（R18 已通过，migration.pending_checks 中的 R18 项已移除）。
  - `verify_progress.py`：FAILURES 0。
- 实现：
  - engine 拆分 `history_start` / `trade_start`（`data_start` 保留为第一代别名）；事件时间线从 history_start 起推进，
    指标、Regime、交易池、策略状态机在 trade_start 之前照常运行；trade_start 之前的信号在仲裁前丢弃并计入漏斗 `PRE_TRADE`；
    净值、定投、AccountGuard 盯市、节前平仓只在 trade_start 之后执行。
  - `_warmup_completion_day`：1H 根数与交易日窗口（EMA60+斜率、ATR_d、流动性 20 日、相关性 60 日）同时满足的首个交易日；
    入池规则 10 使用该结果（与 trade_start 无关），`ctx.warmed()` 同步实现。
  - walkforward：样本内每折每尺度独立运行（data_end=折样本内结束、trade_start=折样本内起点）选尺度；
    样本外整段连续运行一次（trade_start=第一折 OOS 起点、data_end=最后一折 OOS 终点），折边界按 `scale_plan` 只 `set_scale`；
    逐折记录按 OOS 区间切分；缓存键 = 代码提交 + 配置哈希 + 数据清单哈希，键变即重算。
  - costs：按设计 §7.2 落实 `[broker]` 规则（max(交易所标准比率, fee_ratio) × 成交额、平今 ×3、
    保证金 = 交易所 + margin_add + 情景压力、品种覆盖节非 nan 优先）；未列出的品种不再报错。
- 设计一致性（§7.1 预热与样本边界）与对照表：

| 设计条目 | 测试函数 |
| --- | --- |
| §7.1 切片等价性（3 个 trade_start） | `tests/test_warmup_boundary.py::test_slice_equivalence_for_three_trade_starts` |
| §7.1 预热充分性（OOS 第一根指标非 NaN、EMA60 斜率已有效） | `tests/test_warmup_boundary.py::test_warmup_is_sufficient_at_trade_start` |
| §7.1 新品种自然加入、研究窗口不缩短 | `tests/test_warmup_boundary.py::test_new_product_does_not_shorten_research_window` |
| §7.1 trade_start 前信号丢弃（PRE_TRADE）、不持仓不计净值 | `tests/test_warmup_boundary.py::test_pre_trade_signals_dropped_and_no_nav` |
| 回归对照：按起点截断输入的实现会使预热断言失败 | `tests/test_warmup_boundary.py::test_truncating_history_breaks_warmup_regression` |
| §7.1 样本外连续运行、折界只换尺度 | `tests/test_walkforward.py::test_continuous_oos_and_scale_plan_keep_state` |
| §7.10 P12 缓存键变化即重算 | `tests/test_walkforward.py::test_cache_key_change_recomputes` |
| §7.1 样本内每折只读该折结束日及之前 | `tests/test_run_guard.py::test_walkforward_never_reads_beyond_fold_bounds` |

- 量化口径（Q1/Q2）：切片等价与预热充分由上述测试覆盖；未按 trade_start 截断指标输入（R18 通过）。
  Q3 本次无真实数据回测运行，无 sanity；c11 另行执行。
- TqSdk 口径：本次改动全离线，无新增联网调用。
- 数字核对：409/12 取自本次实跑输出；R18 由 check_rules 实跑确认 0 PENDING；V23 的 8 项 pending 全部 owner_check = c8。
- 缺陷/设计变更：c7 修复 D-GEN1（预热缺失）；无新增 D-xx；无 DC 记录。
- 结论：c7 通过。

  `ScenarioMarginSource` 由任务 5 注入 TqScenario 并在失败时回退告警（K10）。
- 量化口径（设计 §7.10）：P2/P4（影子账本恢复路径）、P3（bt_lock_days 模拟复位 + flatten_events）、
  P5（scale_usage）、P7（第 13 条次主力换月窗口）、P8（封板容差 2 跳）、P14（相关对只做两两限制）、
  P18（成交后 margin_over_cap）、P19（每根 1H 结算盯市）、P20（E_ref 均值滞后，入金不跳升）、P21（规则 10 预热）、
  P25（T 恒为 1H 根数）、P26（日终结果作用于下一交易日）、P27（尺度切换只换参数不重置）——均有用例覆盖，结论合格。
- TqSdk 会话、联网、回测运行：无。

  - `scripts/check_rules.py` → 违规 0、PENDING 3（R18 归任务 3 c7）、警告 0，退出码 0。
  - `scripts/verify_progress.py` → FAILURES 0，V11、V21 由 PENDING 转为 PASS，退出码 0。
  - 环境提示：pytest 必须在设置 `PYTHONIOENCODING=utf-8` 的同一 shell 内运行，否则子脚本输出的 GBK 字节会让
    `capture_output` 解码失败并产生 38 项假失败（非代码缺陷，规则页第六节第 1 条已要求该变量）。
- 设计一致性（1 号指令第六节 + 设计 §2.5、§7.2、§2.6、§1.6）：
  - settings/universe/strategies/costs 键名与 §2.5、§7.2 逐字一致；第一代键（per_trade_cap、per_lot_margin_cap、
    caution_r_max、pool_feasible_risk、min_stop_atr、core/extended/enabled_extended、merge_threshold、
    strategies.*.products、[runtime].mode）全部删除，出现即报未知键。
  - `[broker]` 数值与 §7.2 一致并在加载时强制（规则页 Q8、V21）：name=徽商期货、fee_ratio=0.0001、
    fee_floor=exchange、close_today_mult=3.0、margin_add=0.01；品种覆盖节可选且允许 nan。
  - 新配置项：equity_ref_days=20、per_trade_pct=0.02、caution_r_pct=0.0133、pool_feasible_ratio=0.92、
    per_lot_margin_pct=0.1667、pool_margin_exit_mult=1.15、pool_exit_days=2、[guard].bt_lock_days=20、
    [portfolio].priority_base=9、[position].max_products_cap=4（基础键，overlay 只能收紧）。
  - universe：[pool] mode=dynamic、permitted_exchanges 四项、excluded/disable 为空、benchmark 10 个；
    [rules] 新增 limit_lock_tol_ticks=2、open_limit_abandon_ticks=1、jump_quantile=0.995、jump_window_days=250；
    [correlation] 改为 pair_threshold=0.7 与 max_per_cluster/sector/sector_direction=1/2/2。
  - strategies：A/B/C/D/E/G/I/K 八个策略齐全，risk_period 按 §2.5（E/G/I=h4，其余 1h），无 products 键，
    tunable ≤ 4，D 的 rsi_short = 100 − rsi_long 在加载时校验。
  - models（§2.6）：Signal.risk_period/ladder_step、OrderIntent.strategy/scale/risk_period/risk_atr/ladder_step、
    PositionState.risk_period/ladder_step/ladder_stop 全部补齐；StrategyContext 增加 active_products/risk_atr/warmed，
    vol_ratio 带 period 参数。
  - 不可变约束：C2、C3、C3a、C4、C5、C6、C7 以及 heat_pct、caution_heat_pct、档位递增均有失败用例（test_config 55 项）。
  - [products.*] 目前 17 个（基准 10 + 第一代已入池 7 个），全市场补齐属 c9（需 S 第 6 步 products_file）。
- 未迁移模块（按 M 第 6 步第 3 条登记 xfail + pending_checks）：cta/universe.py（任务 2 c5）、cta/risk.py（2 c6）、
  cta/portfolio.py（2 c9）、backtest/engine.py 与 backtest/costs.py（3 c7）、cta/broker/sim.py（3 c8）、
  策略 A~D 的品种白名单移除与 risk_period 传参（4 c2）。
- TqSdk 口径（K1~K16）：本次未新增或修改任何 TqSdk 调用，R1~R18 全量扫描通过；scripts/probe_tqsdk.py 只把
  `uni["core"]` 改为第二代 `uni["pool"]["benchmark"]`（读原始 TOML 的元数据），未触碰取数逻辑；
  本会话处于 K12 运维时段，未建立任何 TqApi 会话。
- 量化口径（Q1、Q8）：Q8 由 config 加载校验与 V21 双重保证；本次无回测运行，无 sanity.json 需核对（Q3）；
  Q2 的预热口径仍属任务 3 c7（R18 保持 PENDING）。
- 数字核对：pytest 计数与 xfail 计数取自本次实跑输出；`migration.pending_checks` 60 项 = R18 1 项 + pytest:: 59 项，
  与 pytest XFAIL 列表逐条对应。
- 缺陷/设计变更：无新增缺陷、无 DC 记录；未作废任何研究判定（本阶段无研究运行）。
- 结论：c8 通过。任务 1 剩余 c9~c11 依赖 S 第 6、7 步（products_file 与新快照），在本会话 K12 时段内无法补做。

## 2026-12-03 S-准备 第6步（TqSdk 实测与全市场品种发现）复核

- 机械复核：`pytest tests -q` 302 passed / 59 xfailed / 23 xpassed（guard_run 900s，退出码 0）；
  `check_rules.py` 违规 0、PENDING 3（R18）；`verify_progress.py` FAILURES 0。
- 实测：`progress/probe/probe_20261203.json` P1~P11 全部 ok（逐项耗时见 decisions.md 第 6 步补测表）。
  P1 1H 8000 根 2022-03-07 09:00 ~ 2026-12-03 14:00；P2 1D 2016-01-05 ~ 2026-12-03 且 `all_beijing_midnight = true`；
  P4 `n=2000` 完整；P6 1172 个交易日；P8 TqBacktest 可用；P11 全市场 77 个品种可用、33 个满足 3 万元单手保证金 ≤ 5,000。
- 设计一致性：`limit_pct = round(upper_limit / pre_settlement − 1, 3)`（§3.10 第 3 条）；17 个已配置品种中仅 SA 由 0.071 修正为 0.07。
  表外 13 个品种按 §4.1"归入最近板块、cluster 取品种代码"处理并记入 decisions.md。
- TqSdk 口径：K1（未使用付费接口；P7 仅探针，带 `rules:allow-probe`）、K2（8000 根）、K3（单会话、订阅一次、deadline）、
  K5（纳秒时间戳转北京时间）、K6（保证金/手续费取 `underlying_symbol` 具体合约）、K9（探针用 TqSim）、K13（凭据只读环境变量）、
  K16（串行、单取数会话）。反向核对技能包 market-data.md / object-fields.md：`query_quotes(ins_class="CONT")` 返回
  **SymbolList（字符串列表）**，不是 DataFrame——已按实测修正（原实现的 `iterrows()` 即由此报错）。
- 量化口径：本次仅为取数与配置生成，不涉及回测/指标/策略/风控计算（Q1 无适用条目）；无回测运行，无 sanity（Q3）。
- 缺陷：
  - D-23 CLOSED：`scripts/probe_tqsdk._universe()` 仍返回第一代 `core/extended`，第二代探针直接 KeyError。
    修复：改读 `[pool].benchmark` 与 `permitted_exchanges`；提交 748c47b。
  - D-24 CLOSED：P3 逐品种串行等待导致 120 秒超时（`TIMEOUT 120`，退出码 124）。
    修复：改为批量订阅后统一等待；重跑 21.6 秒通过；同一提交 de69554。
  - D-25 CLOSED：`snapshot_raw.py --products-file` 把已解析的 `{品种: 交易所}` 再取 `item["exchange"]`，
    作业启动即 `TypeError: string indices must be integers`（exit_code 1）。
    修复：`exchanges = dict(discovered)`；修复后作业重启运行中。
- 未作废任何研究判定（本阶段无研究运行）。无新增 DC（P7 的口径结论沿用 DC-03）。
- 结论：S 第 6 步通过；第 7 步（全市场快照）作业运行中；任务 1 c9 通过。

## 任务1 c9 对照（universe.toml 全市场品种）

| 设计条目 | 实现/证据 |
| --- | --- |
| §3.10 第 1 条：按 permitted_exchanges 查询主连并解析品种 | `scripts/discover_products._list_cont`（query_quotes ins_class=CONT） |
| §3.10 第 2 条：取当前主力 quote 字段与保证金估算 | `discover()`；输出 `progress/probe/products_20261203.json` |
| §3.10 第 3 条：exchange/sector/cluster/limit_pct 写入 [products.*] | `config/universe.toml` 77 个品种；`tests/test_config.py::test_all_discovered_products_present` |
| §4.1 表外品种归类 | decisions.md「表外品种归类」13 个品种 |


## 任务1 c10/c11 复核（2026-12-04）

| 命令 | 结果 |
| --- | --- |
| `scripts/guard_run.py --timeout 900 -- .venv/Scripts/python.exe -m pytest tests -q` | `311 passed, 59 xfailed, 23 xpassed`（exit 0） |
| `.venv/Scripts/python.exe scripts/check_rules.py` | `违规 0 条，PENDING 3 条（R18），警告 0 条`（exit 0） |
| `.venv/Scripts/python.exe scripts/verify_progress.py` | `V1–V23 全 PASS，FAILURES 0`（exit 0） |

- **c10**：后台作业 `sync_c10b`（`scripts/sync_data.py --from-raw data/raw/20261201 data/raw/20261203 --date 20261203`，`exit_code = 0`），
  数据报告 `progress/data_manifest/report_20261203.json`。
  合并统计（设计 §3.4）：20261201 快照 1023 个文件、新增 1,187,760 行；20261203 快照 5309 个文件、新增 4,598,115 行；
  重叠差异 0 行、缺口 0；本地库合计 5309 个序列、5,785,620 行。质量门禁拒绝 2 项
  （`DCE.b1901` 1H/1D：快照内 `low = 0.0`，按 §3.7"拒绝写入并记录"），异常失败 0，`core_missing = []`。
  基准 10 品种（c、m、RM、MA、TA、v、bu、rb、FG、SA）：复权 1H 行数 11,651–16,539，
  `max_error_ticks = 0.0`、`KQ.i@` 日收益相关系数 0.9764–0.9950（≥ 0.95，无 WATCH）→ **c5 条件仍满足**。
  `research_start = 20180116`（基准品种复权 1H 起点中位数所在交易日，§3.10 第 6 条），`research_end = 20260529`
  → 2027 个交易日、Walk-Forward 12 折（末折样本外 20250701–20251231）。每个品种的 `start`/`end`/`rows`/
  `roll_gap_fallback` 已写入报告 `adjusted` 节；`roll_gap_fallback` 只出现在不活跃品种
  （JR 18、PM 18、RI 18、LR 16、WH 14、ZC 14、bb 31、RS 8、wr 8、fb 3、CY 2、b 1），基准品种全部为 0。
- **c11**：报告 `next_main_check` 抽查 10 个（品种, 交易日），全部 `ok`（次主力到期日晚于主力、前一交易日 `close_oi`
  在全部候选合约中最大）。样本：FG 20230223 FG305→FG309、MA 20241216 MA505→MA509、MA 20260615 MA609→MA701、
  SA 20240731 SA409→SA501、SA 20241129 SA501→SA505、TA 20220823 TA301→TA305、c 20240221 c2405→c2407、
  c 20250813 c2509→c2511、m 20221026 m2301→m2305、v 20231218 v2405→v2409。
- **设计一致性**：§3.5 第 3 条换月价差改为"d 之前 5 个交易日内两合约都有成交的最近同一根 1H"，找不到时回退到各自
  最后一根有成交 1H 并把该换月计入 `roll_gap_fallback`（`RollMap.gap_between_detail` / `roll_gap_events` /
  `roll_gap_stats`）；§3.2、§3.10 第 4 条次主力与 `next_main(product, day)`（`cta/data/term.py`）；
  §3.4 多快照合并（`merge_snapshot`）；§3.10 第 5~7 条数据可用起点、`research_start` 与折数入报告。
- **TqSdk 口径**：本次改动全离线，无新增联网调用；`next_main` 只读本地库（K6/K7：不用 `expired=False`），
  到期日由 `contracts.json` 的 `expire_datetime`（Unix 秒）按北京时间换算（K5）。
- **量化口径**：Q2 研究边界不变（`store.load(..., end=)` 与 `RollMap.adjusted(..., end=)` 仍由调用方传 `research_end`）；
  Q3 本次无回测运行、无 sanity；Q1 相关条目为换月价差与次主力选取口径，均按设计收紧，未触及收益/风险判据。
- 新缺陷：无。设计变更：无。作废研究判定：无。

### 任务1 对照表（c10/c11 补充）

| 设计条目 | 测试函数 |
| --- | --- |
| §3.5 第 3 条 换月价差取"同一根 1H"与回退统计 | `tests/test_roll.py::test_gap_prefers_same_1h_bar`、`test_gap_ignores_bar_outside_lookback_window`、`test_roll_gap_fallback_counted` |
| §3.2、§5.8 次主力与 `next_main`（到期晚于主力、前一日 `close_oi` 最大、并列确定性） | `tests/test_term.py::test_next_main_requires_later_expiry_and_largest_prev_oi`、`test_next_main_tie_breaks_by_later_expiry`、`test_next_main_none_without_later_contract`、`test_expiry_day_uses_beijing_date` |
| §3.10 第 4 条 次主力日线（真实价格） | `tests/test_term.py::test_next_main_daily_uses_picked_contract_daily_bar` |
| §3.4 多快照合并（较新为准、差异计数） | `tests/test_store_sync.py::test_merge_snapshot_newer_wins_and_counts_diff` |

## 2026-12-05 任务3 c8 撮合补充（第二代）

### 机械复核

| 命令 | 结果 |
| --- | --- |
| `scripts/guard_run.py --timeout 900 -- .venv/Scripts/python.exe -m pytest tests -q` | `428 passed in 68.48s`（退出码 0） |
| `.venv/Scripts/python.exe scripts/check_rules.py` | 违规 0 / PENDING 0 / 警告 0 |
| `.venv/Scripts/python.exe scripts/verify_progress.py` | FAILURES 0 |

环境备注：pytest 必须在同一 shell 内设置 `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`（规则页第六节第 1 条）。

### 实现（设计 §7.1、§6.1、§4.6、01-data §3.7）

- 换月边界换算：新增 `cta/data/roll.shift_price_across_roll(price, gap)`（`ref_new = ref_old + gap`），
  回测在每根开盘撮合前对“旧合约挂单、执行根已换到新主力”的 `OPEN` 意图按该次换月 `gap` 换算并重新排队
  （`BacktestEngine._translate_roll_entries`，`stats.roll_ref_shift` 计数）；持仓平仓仍按旧合约（§6.2）。
- 开盘贴板：`SimBroker` 新增 `is_open_at_limit`，开仓方向上 `O` 距涨跌停价 ≤ `open_limit_abandon_ticks`（1）跳
  → `ENTRY_ABANDON`。
- 封板容差：`SimBroker` 的封板判定统一读取 `limit_lock_tol_ticks`（2 跳），开仓、平仓、止损三条路径一致。
- 阶梯止损：撮合使用 `StopManager` 收紧后的 `pos.stop`（含 `ladder_stop`），成交价 = `min(stop, O) − slip_stop`。
- 盯市时点：每根 1H 结算改为“先按收盘价盯市并迁移 AccountGuard 状态，再仲裁”（`_mark()` 前移），
  回撤、单日亏损、风险度都在该时刻判定（§4.7「权益计算频率」）。
- 可疑跳变：新增 `cta/data/quality.suspicious_jump_days`（单根涨跌幅 > max(`limit_pct`×1.2,
  近 `jump_window_days` 交易日 `jump_quantile` 分位)，换月处断开），`Market.jump_days` 接入；
  引擎当日把该品种加入熔断阻断集合（禁止开仓），并写入入池规则 7 的 `data_clean`。
- 清理：`migration.pending_checks` 中 owner_task = "3" 的 8 项已改写为第二代断言并移除。

### 任务3 对照表（c8 补充）

| 设计条目 | 测试函数 |
| --- | --- |
| §6.1、§7.1 换月边界 `ref_new = ref_old + gap`（回测与实盘共用函数） | `test_sim_broker.py::test_shift_price_across_roll`、`test_engine.py::test_roll_boundary_entry_ref_converted_by_gap` |
| §7.1 开盘贴板 ≤ `open_limit_abandon_ticks` → ENTRY_ABANDON（多空两向） | `test_sim_broker.py::test_open_at_limit_abandons_entry` |
| §7.1 封板容差 2 跳（`limit_lock_tol_ticks`） | `test_sim_broker.py::test_limit_lock_two_tick_tolerance` |
| §4.6、§7.1 阶梯止损在撮合中生效 | `test_sim_broker.py::test_ladder_stop_effective_in_matching` |
| §7.1「时序」每根 1H 结算按收盘价盯市、状态先于仲裁迁移 | `test_engine.py::test_mark_to_market_state_updated_before_arbitration` |
| 01-data §3.7 可疑跳变当日禁止开仓 | `test_engine.py::test_suspicious_jump_blocks_entries_on_that_day` |
| §7.1 禁止同根成交、时段首根滑点、放弃、封板顺延、平今（第一代条目，第二代重跑） | `test_sim_broker.py` 原有 12 项（已去掉 xfail） |

### 设计一致性 / TqSdk 口径 / 量化口径

- 设计一致性：`limit_lock_tol_ticks`、`open_limit_abandon_ticks`、`jump_quantile`、`jump_window_days` 均取
  `config/universe.toml [rules]`，与 00-overview §2.5 及设计 §7.1 的数值一致；未越过规则页第四节约束。
- TqSdk 口径：本次改动全离线，无新增 TqSdk 调用；`cta/data/roll.py`、`cta/broker/sim.py`、`cta/data/quality.py`
  与 `backtest/engine.py` 均不导入 tqsdk。
- 量化口径：P6（换月 gap 换算）、P8（封板容差）、P19（每根 1H 盯市）、P31（快照字段只按设计使用）有对应用例；
  本次为合成数据单元/行为测试，未做真实数据回测（c11 另行执行），无 sanity.json。
- 缺陷/设计变更：无新增 D-xx、无 DC；未作废任何研究判定（当前无研究运行）。
- 结论：c8 通过；任务 3 剩余 c9（影子账本）、c10（sanity 与 metrics 新字段）、c11（真实数据行为检查）。


## 2026-12-05 任务3 c9 影子账本 / c10 sanity 与 metrics 新字段（第二代）

### 机械复核

| 命令 | 结果 |
| --- | --- |
| `scripts/guard_run.py --timeout 900 -- .venv/Scripts/python.exe -m pytest tests -q` | `445 passed in 75.93s`（退出码 0） |
| `.venv/Scripts/python.exe scripts/check_rules.py` | 违规 0 / PENDING 0 / 警告 0 |
| `.venv/Scripts/python.exe scripts/verify_progress.py` | V1~V23 全 PASS，FAILURES 0 |

### c9 影子账本（设计 §4.7、§7.1、§5.10 第 7 条）

- 新增 `backtest/shadow.py`：`ShadowLedger` 维护 pending 开仓、持仓与平仓记录；撮合与 `SimBroker`
  同规则（下一次开盘 ± 滑点、时段首根额外滑点、开仓放弃 `abandon_dev_atr`、开盘贴板
  `open_limit_abandon_ticks`、封板 `limit_lock_tol_ticks`、成交定止损、入场根起检查止损、
  保守取 `min(stop, O)`），平仓按 `trading_day` 判定平今。
- 引擎 wiring：`_shadow_signals`（策略 `EXIT` 或反向 `ENTRY` → 下一次开盘平影子仓，不反手）、
  `_shadow_rejections`（`REJECT_RISK:*` 与策略暂停导致的 `IGNORE_OTHER_OWNER` → 写入影子账本；
  已有真实持仓或在途的品种不重复开）、`_run_shadow`（每根开盘撮合与逐根止损）、运行结束
  `close_remaining`。影子平仓调用 `AccountGuard.on_shadow_result`（HALT_NEW 期间累计 R）与
  `on_trade_result(shadow=True)`（策略暂停后影子累计 ≥ +2R 恢复）。
- 恢复路径：`LOCKED` 持续 `bt_lock_days` 后模拟人工复位（`guard._sim_reset`，已有）并在
  c10 把 `flatten_events` 写入 `metrics.meta`；`HALT_NEW`、策略暂停、`LOCKED` 在回测中均可达恢复。

### c10 sanity 与 metrics（设计 §7.3、§7.4）

- 新增 `backtest/sanity.py`：S1~S8 全部实现（S1 连续 20 个交易日指标无效；S2 折内前半/后半
  TRIGGERED；S3 首笔信号距折起点 40 个交易日且 ACTIVE ≥ 3；S4 非 NORMAL / 暂停连续 60 个交易日
  且影子账本无交易；S5 单一拒绝原因 > 80% 记 WARN；S6 实际最大 K 线交易日 > `data_end`；
  S7 fold 缓存键不一致仍复用；S8 实际/预期笔数 < 0.6 记 WARN，无预登记跳过）。
- `metrics.json`：`groups` 增加「折」；`meta` 增加 `flatten_events`、`scale_usage`、
  `is_trades_by_fold`、`penalty_folds`（样本内笔数 < 100 的折数，设计 §7.2）。
- `walkforward.execute_walkforward`：记录逐折逐尺度样本内笔数、给样本外交易打 `fold` 标记；
  `run.py` 每次运行写 `sanity.json`，非 `diag` 轮次从 `progress/rounds/<轮次>.md` 读取
  `预期笔数：<整数>` 计算 S8，并把 fold 缓存键交给 S7。

### 任务3 对照表（c9 / c10 补充）

| 设计条目 | 测试函数 |
| --- | --- |
| §4.7 HALT_NEW 期间影子账本开平仓、按 R 记账 | `test_shadow_ledger.py::test_shadow_entry_and_stop_records_r` |
| §4.7 HALT_NEW → CAUTION 恢复时点（冷却满且影子累计 > 0R） | `test_shadow_ledger.py::test_halt_recovery_waits_for_cooldown_and_positive_shadow_r` |
| §4.7 影子累计不为正时不得自动恢复 | `test_shadow_ledger.py::test_halt_without_shadow_profit_stays_halted` |
| §4.7 被风控拒绝的 ENTRY 在引擎中写入影子账本 | `test_shadow_ledger.py::test_engine_writes_shadow_ledger_for_rejected_entry` |
| §7.3 S1~S8 判定与正常情形 | `test_sanity.py`（11 项） |
| §7.3 `groups` 含折、`meta` 四个新字段 | `test_metrics.py::test_metrics_meta_has_fold_group_and_backtest_fields` |
| 设计 §7.2 `penalty_folds`（样本内笔数 < 100） | `test_metrics.py::test_metrics_meta_has_fold_group_and_backtest_fields`、S8 跳过逻辑 |

### 缺陷

- D-23（CLOSED）：`backtest/run.py` 在第 312 行先使用 `store.load_contracts()`、第 313 行才构造
  `KlineStore` → 任何命令行回测都以 `UnboundLocalError` 退出。复现：
  `tests/test_run_guard.py::test_run_main_builds_store_before_cost`（旧代码输出含
  `UnboundLocalError`）。修复：先构造 `KlineStore`，再构造 `CostModel`。
- D-24（CLOSED）：`backtest/engine.py::_coverage_stats` 用 `frame[frame["trading_day"] >= start]`
  被 check_rules R18 误判为「按 trade_start 截断指标输入」。修复：改为
  `frame[frame["trading_day"].ge(begin)]`（该切片只用于覆盖率统计，不参与指标计算）。
- D-25（CLOSED）：真实数据 c11 首次运行 `ValueError: c 保证金率缺失且快照无法反算（symbol='DCE.c2205'）`。
  根因：快照 `contracts.json` 中已退市合约的 `margin` / `commission` 为 null，`CostModel` 只查该合约
  自身字段，未按设计 §7.2 回退到「该品种当前主力合约」反算。修复：`CostModel._current_symbol`
  取该品种未到期且含快照字段的最近到期合约，`_exchange_rate` 与 `margin_rate` 在其字段缺失时回退；
  复现测试 `tests/test_costs.py::test_expired_contract_falls_back_to_current_main_snapshot`。
  该缺陷位于 `backtest/`（决策范围），研究闸门尚未审查（audit = none），不产生作废判定。
  修复后复核：pytest `446 passed in 84.96s`（guard_run 900 s，exit 0）；check_rules 违规 0 /
  PENDING 0 / 警告 0；verify_progress FAILURES 0。
- D-26（CLOSED）：c11 第二次运行出现「861 条信号全部 `REJECT_RISK:UNIVERSE:EXCLUDED`、样本外 0 笔成交、
  sanity S5 WARN」。按规则页 Q4 先排查：`BacktestMarginSource` 只读 `costs.toml [products.<品种>].broker_margin_rate`，
  而 `costs.toml` 按设计 §7.2 只列 [broker] 规则、无品种覆盖 → 保证金率恒为 nan → 入池规则 2
  `missing_margin` → 全部品种 EXCLUDED。复现：`tests/test_universe.py::test_backtest_margin_falls_back_to_snapshot_when_no_override`。
  修复（设计 §4.2、§7.2）：`BacktestMarginSource` 增加 `contracts` 参数，未配置覆盖时用快照中该品种当前
  上市合约反算 `margin / (pre_settlement × 乘数) + [broker].margin_add`（压力情景再加 `margin_add_stress`）；
  `backtest/engine.py` 注入 `store.load_contracts()`。
- D-27（CLOSED）：c11 第三次运行的 `funnel` 中 `TRIGGERED` 恒为 0（S2/S3 形同虚设）。根因：
  `BacktestEngine._funnel_count` 以 `strategy.machine.state` 计数，哑策略（及多数策略）在产生
  ENTRY 信号时状态为 `IDLE/ARMED`，成交后才进入 `IN_POSITION`，从不经过 `TRIGGERED`。修复：
  `TRIGGERED` 改为按仲裁前 `ENTRY` 信号数累计（与设计 §7.3 口径一致），其余状态仍按状态机计数；
  复现测试 `tests/test_engine.py::test_funnel_counts_triggered_entries`。
- 说明（非缺陷）：c11 第四次运行 `sanity.json` 出现 S7 FAIL「fold 缓存键与当前不一致」，原因是运行期间
  本会话提交了 584840b（缓存键含 git 提交），属于 S7 的正确行为；确认后不改代码，等提交完成再重跑
  （第五次）。这同时验证了设计 §7.10 P12 的缓存键确实包含代码提交。

## 2026-12-05 任务3 c11 真实数据行为检查（第二代，维修后通过）

### 运行

命令（后台作业 `c11_dummy_wf5`，exit 0，运行 9 分 33 秒）：

```text
python -m backtest.run --round diag --strategies DUMMY --scale normal --mode wf \
  --strategy-module tests.fixtures.dummy_strategy
```

产物：`runs/diag/normal-diagnostic-20261205-052947/`（kind = diagnostic，trials = 0，data_end = 20260529，
折叠 4 折：2024-03-01–2024-08-30、2024-09-02–2025-02-28、2025-03-03–2025-08-29、2025-09-01–2026-02-27）。

### sanity.json（verdict = WARN，非 FAIL）

| 项 | 结果 | 明细 |
| --- | --- | --- |
| S1 覆盖率 | PASS | 2 个品种，最长「有数据但指标无效」连续交易日 < 20（实际 0） |
| S2 信号漏斗 | PASS | 各折前半 / 后半 TRIGGERED 未出现单侧为 0 而另一侧 ≥ 10 |
| S3 交易时间分布 | PASS | 各折首笔 TRIGGERED 距折起点均在 40 个交易日内（每折均为 0） |
| S4 状态机停滞 | PASS | 最长非 NORMAL 436 个交易日、最长暂停 340 个交易日，期间影子账本有交易（205 笔） |
| S5 拒绝原因集中度 | WARN | `IGNORE_OTHER_OWNER` 占 87%（802 条）——同一策略在同一品种反复出信号、已有持仓时被忽略，哑策略的预期行为 |
| S6 数据边界 | PASS | 实际最大 K 线交易日 20260227 ≤ data_end 20260529 |
| S7 缓存一致 | PASS | fold 缓存键与当前代码 / 配置 / 数据清单一致 |
| S8 笔数对照 | PASS | 诊断运行无预登记「预期笔数」，按设计跳过 |

### 每折首笔 TRIGGERED 距折起点与每月 TRIGGERED 数（规则页 Q7）

| 折 | 区间 | 首笔距折起点（交易日） | 每月 TRIGGERED |
| --- | --- | --- | --- |
| 0 | 20240301–20240830 | 0 | 2024-03:25、04:21、05:35、06:20、07:47、08:44 |
| 1 | 20240902–20250228 | 0 | 2024-09:38、10:28、11:33、12:44、2025-01:25、02:30 |
| 2 | 20250303–20250829 | 0 | 2025-03:45、04:42、05:31、06:36、07:46、08:37 |
| 3 | 20250901–20260227 | 0 | 2025-09:41、10:32、11:30、12:47、2026-01:31、02:20 |

任何一折都没有「前半段为 0、后半段正常」的冷启动特征；样本外实际成交 28 笔、影子账本 205 笔。
`is_trades_by_fold`（样本内各折笔数）：折0 44、折1 10、折2 95、折3 72；`penalty_folds` = 4
（均 < 100 笔，哑策略无优化意义，仅验证引擎）。`scale_usage`：normal 16 次、conservative 10 次
（CAUTION 强制保守尺度生效）。`flatten_events` 为空。

### 复核与结论

- 机械复核：pytest `448 passed in 84.06s`（guard_run 900 s，exit 0）；check_rules 违规 0 / PENDING 0 /
  警告 0；verify_progress FAILURES 0。
- 数字核对：以上数字全部来自 `runs/diag/normal-diagnostic-20261205-052947/` 的 `sanity.json`、`meta.json`
  与 `folds/oos.json`（分析脚本 `scripts/diag_wf_funnel.py` 的输出，作业 `c11_analyze2`）。
- 设计一致性：c11 要求「哑策略真实数据 wf、sanity 不为 FAIL、每折首笔与月度 TRIGGERED 如实报告」全部满足；
  本运行 kind=diagnostic、trials=0，不登记到任何研究轮次。
- TqSdk 口径：全程离线（本地数据），未建立 TqApi 会话。
- 量化口径：Q2（预热与样本边界）由 S1–S3 与 4 折月度分布验证；Q3（sanity 强制生成）已满足；
  Q4（结果反常先排查）在 D-26 / D-27 中记录并修复。
- 结论：c11 通过；任务 3 全部 c1~c11 完成。**注意：c11 是引擎验证运行，哑策略的 28 笔成交不代表任何策略表现。**


### 设计一致性 / TqSdk 口径 / 量化口径

- 设计一致性：S1~S8 阈值（20、10、40/3、60、80%、0.6）与 §7.3 表格一致；`penalty_trades`
  阈值 100 与 §7.2 一致；`flatten_events`、`scale_usage` 名称与 §7.3 一致；未越过规则页第四节约束。
- TqSdk 口径：本次改动全离线；`backtest/shadow.py`、`backtest/sanity.py` 不导入 tqsdk。
- 量化口径：P2/P4（影子账本恢复路径）、P3（`bt_lock_days` + `flatten_events`）、P5（`scale_usage`）、
  P12/S7（fold 缓存键）、P13（`is_trades_by_fold` / `penalty_folds`）、P23/P24（sanity 强制生成与 S8）
  均有对应测试。本次为合成数据单元/行为测试，真实数据运行与 sanity.json 产物在 c11 执行。
- 结论：c9、c10 通过；任务 3 剩余 c11（真实数据行为检查）。


## 2026-12-05 任务4 策略实现（第二代）复核

- 机械复核：`pytest tests -q` 490 passed（guard_run 900 s）；`check_rules` 违规 0 / PENDING 0 / 警告 0；
  `verify_progress` V1~V23 全 PASS，FAILURES 0。
- 缺陷：
  - **D-28 CLOSED**：`BacktestEngine._products_of` 读取 `StrategyCfg.products`（该字段不存在），真实策略一构造即
    `AttributeError`；任务 3 c11 用哑策略（自带 `PRODUCTS`）未覆盖。修复：无白名单时返回
    `cfg.universe.candidate_products()`；`backtest/run.py` 的真实策略运行默认全池。提交 `879c1d3`。
  - **D-29 CLOSED**：`_contracts_of` 只取主连序列出现过的合约，次主力不在换月表时永远无法选到，期限结构 ry 恒 None。
    修复：候选合约取本地库中该品种全部有 1d/1h 文件的合约（与 `cta.data.term.next_main` 同一候选集）。提交 `f066342`。
  - **D-30 CLOSED**：`Strategy` 缺少默认 `on_day_end`，引擎新增日终调用后全部测试替身报错。修复：基类默认无操作（设计 §5.1 接口）。
    提交 `f066342`。
  - **D-31 CLOSED**：`RollMap` 的 `_splice_parts`、换月价差与 `last_close_before` 对同一具体合约反复读 CSV（每个换月两次），
    全池（77 品种 × 约 35 个合约）单次运行在 20 分钟时仍未完成准备阶段，研究诊断不可用。修复：合约序列/有成交行/换月表
    三级 LRU 缓存（容量 64）；缓存命中不改变任何数值（回归测试比较前后 `adjusted` 帧完全一致）。提交 `4e1ac36`。
- 设计变更：**DC-10**（`StrategyContext.next_trading_day()` 与 `on_day_end` 的日终读取时点、期限结构口径），已更新
  00 §2.6、03 §5.1/§5.7/§5.9。
- TqSdk 口径：本次改动全离线，无新增联网调用；未使用付费接口；`check_rules` R1~R18 全通过。
- 量化口径（Q1）：涉及 P1（预热/切片）、P5（尺度切换不重置状态）、P19（盯市时点）、P25（T 恒为 1H 根数）、
  P26（日终输入次日生效）、P27（尺度切换）、P30（无未来函数）；对应测试见下表。

### 任务4 c4 warmup_bars 与窗口逐项核对

| 策略 | warmup_bars（1h/h4/1d） | 用到的窗口 | 结论 |
| --- | --- | --- | --- |
| A | 300 / 200 / 120 | 通道 N≤40；ATR SMA atr_sma_len=100；ATR(1H,20)；ΔOI 回看 3 + SMA20；vol_ratio 20 个交易日；日线 EMA60+斜率5+ATR_d20 | 300 ≥ 100+40；120 ≥ 65 且 ≥ 20 交易日；200 ≥ H4 通道 + ATR20 |
| B | 300 / — / 120 | EMA60、swing_lookback 20、W≤6、ATR20；日线 EMA60+斜率5 | 300 ≥ 60+20+2；120 ≥ 65 |
| C | 300 / — / 120 | BBW 分位 250 + BOLL20 = 270；ATR20；vol_ratio 20 日；日线 EMA60+斜率5 | 300 ≥ 270；120 ≥ 65 |
| D | 300 / — / 120 | BOLL20 + RSI14 + ATR20 + trigger 3；ADX_d 14；日线 EMA60+斜率5 | 300 ≥ 20+2；120 ≥ 65 |
| E | 300 / 60 / 120 | 日线 L≤60 + 1；EMA60_d；1H EMA20；风险 ATR(H4,20) | 120 ≥ 61；300 = 60 根 H4 ≥ 20 |
| G | 300 / 200 / 120 | 信号周期 s≤60、f+斜率回看≤25、cross_window≤6；风险 ATR(H4,20)；日线 EMA60+斜率5 | 300 ≥ 60+5+2；200 ≥ 20 |
| I | 300 / 60 / 120 | 日线 EMA60+斜率5、确认 2 日；1H EMA20；风险 ATR(H4,20) | 120 ≥ 65；60 根 H4 ≥ 20 |
| K | 300 / — / 120 | Keltner 20 + ATR20、N≤30、W≤3；日线 ADX14 + EMA60+斜率5 | 300 ≥ 30+20+3；120 ≥ 65 |

### 任务4 c5 真实数据行为检查（诊断失败的首轮排查，D-32）

- 首轮诊断作业 `t4_diag_all`（2026-12-05 07:13–09:32）8 个策略全部 exit 1，`runs/diag/` 下没有新运行目录。
  日志末尾完全相同：`ValueError: LR 保证金率缺失且快照无法反算（symbol='CZCE.LR205'|'CZCE.LR207'）`，
  抛出位置 `backtest/engine.py::_arbitrate` → `_facts` → `backtest/costs.py::margin_rate`。
- 复现与定位：LR（晚籼稻）在 `data/kline/1h/` 有 K 线、`contracts.json` 有合约元数据，但快照 `margin` 全为 `None`
  （近乎无成交品种，交易所口径每手保证金取不到）。该品种在交易池中按设计 §4.2 规则 2 判为 `missing_margin` → EXCLUDED，
  策略不会对它开仓；但 `_arbitrate` 原本对该结算时刻**所有有行情的品种**计算 `OrderFacts`，因此任何品种的信号都会触发
  与信号无关的 LR 成本计算并抛错。全市场核对（`data/kline/1h` 的 77 个主连品种 × `data/raw/20261203/contracts.json`
  未到期合约的 `margin`）：只有 LR 一个品种缺少可用保证金快照。
- **D-32（OPEN → CLOSED）**：`_arbitrate` 对全部品种计算费用与保证金，导致保证金数据缺失的无关品种中断整次运行。
  复现测试（先失败后通过）：`tests/test_engine.py::test_arbitration_skips_products_without_signal`、
  `tests/test_engine.py::test_entry_signal_without_margin_is_rejected`（夹具品种 `lr` / `CZCE.LR207`，`margin = None`）。
  修复：只为本批产生信号的品种计算 `OrderFacts`；信号品种自身缺保证金率时按设计 §7.2「校验失败的信号与实盘一样被拒绝」
  记 `REJECT_RISK:missing_margin` 到影子账本（新增 `Portfolio.reject`），不中断运行。修复提交 `38cf58a`。
- 修复后机械复核：`pytest tests -q` **493 passed**（guard_run 900 s，44.93 s，无 xfail）；`check_rules` 违规 0 / PENDING 0 / 警告 0；
  `verify_progress` V1~V23 全 PASS，FAILURES 0。
- 量化口径（Q1）：P5（尺度切换）、P19（盯市时点）、P30（无未来函数）不受影响；本次改动只改变"哪些品种参与成本计算"，
  不改变任何品种自身的成交价、费用或滑点口径；影子账本新增原因只用于统计被拒信号。
- 首轮诊断运行不产生 `runs/` 输出，因此不计入任何轮次、不作废任何研究判定（build 阶段，无研究轮次在跑）。
- 次轮：修复后重跑 8 个策略的 normal/single 诊断（作业 `t4_diag_all2`），结果追加在下方「c5 结果」节。

### 任务4 c5 第二轮：首两次诊断暴露的 sanity 口径缺陷（D-33/D-34/D-35）

D-32 修复后，第一份完成的诊断运行（目录 `normal-diagnostic-20261205-101113`，策略 B；该目录后来发现是 A、B
同秒启动共用，已改名为 `-COLLIDED` 留档）sanity 判 **FAIL**：

- S1 FAIL `指标无效连续交易日达到上限：WH:23`：WH（强麦）只有零星 K 线、20 日均成交量几乎为 0，
  交易池始终判 EXCLUDED，却仍被 `_coverage_stats` 计入「有数据但指标无效」。设计 §7.3 S1 的口径是
  **「已可交易品种」**，因此这是统计口径缺陷。
- S3 FAIL `折0:首信号842日/ACTIVE 45`：单次运行（`--mode single`）的折起点取的是**日历首日 20140102**，
  而实际数据最早交易日是 20160215；同时「同期 ACTIVE」被实现成整折最大值（45），而设计 §7.3 S3 要求的是
  「同期」——折起点附近窗口内的池子状态。
- S5 WARN `REJECT_RISK:SYSTEM_STATE:guard_halt_new 占 94%（5277 条）`：账户风控 2019-04 起 HALT_NEW，
  一直未恢复（最长非 NORMAL 1777 个交易日）。按设计 §4.7，恢复需要「冷却期已满 且 影子账本累计 R > 0」；
  该运行影子账本有交易（S4 PASS），但累计 R 从未转正，说明是策略 B 本身没有正期望，属于保护性停开仓，
  不是状态机缺陷（恢复路径存在）。B 的 TRIGGERED 合计 5356（2018 年起每月 30~90），非零。

修复（均为代码与设计口径一致化，不改变任何成交价、费用、滑点或判定门槛）：

- **D-33 CLOSED**：`BacktestEngine._coverage_stats` 只统计该品种为 **ACTIVE** 的交易日
  （新增 `self._active_days`，在 `_start_day` 记录当日可交易品种；`--no-universe` 按全部交易日）。
  回归测试 `tests/test_engine.py::test_coverage_counts_only_active_days`。
- **D-34 CLOSED**：单次运行折起点改为「实际产生净值的首个交易日」（`backtest/run.py::first_data_day`）；
  `backtest/sanity.py` 的 S3 只取折起点起 40 个交易日窗口内的 ACTIVE 最大值。
  回归测试 `tests/test_sanity.py::test_s3_uses_active_count_in_first_window`、
  `tests/test_run_guard.py::test_run_dir_is_unique_and_fold_start_uses_data`。
- **D-35 CLOSED**：`runs/<轮次>/<尺度>-<kind>-<时间戳>` 同秒启动的两次运行会互相覆盖（A、B 的输出写进同一目录）。
  改为 `backtest/run.py::unique_run_dir`：目录已存在时追加 `-2`、`-3`……。
  回归测试同上（`test_run_dir_is_unique_and_fold_start_uses_data`）。

修复后机械复核：`pytest tests -q` **496 passed**（guard_run 900 s，47.39 s，无 xfail）；
`check_rules` 违规 0 / PENDING 0 / 警告 0；`verify_progress` V1~V23 全 PASS，FAILURES 0。修复提交 `3bf2574`。

量化口径（Q1）：涉及 P1（预热与折起点）、P23（结果反常先排查）、P31/P33（确定性与可复现：运行目录唯一）。
本次改动只影响 sanity 的统计口径与运行目录命名，不改变策略信号、成交、净值或任何判定门槛。

### 任务4 c5 真实数据行为检查（结果，2026-12-05）

每个策略：normal 尺度、`--mode single`、`--round diag`、研究期（data_end = 20260529），kind = diagnostic、trials = 0。
只用信号与覆盖率；以下数字来自各运行目录的 `sanity.json` 与 `funnel.json`。

| 策略 | 运行目录 | sanity | S1~S8 | 成交笔数 | TRIGGERED 合计 | TRIGGERED 月数 | 月均 | 最小/中位/最大月 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A | `normal-diagnostic-20261205-113630` | WARN | S1:PASS S2:PASS S3:PASS S4:PASS S5:WARN S6:PASS S7:PASS S8:PASS | 37 | 4788 | 103 | 46 | 1/36/165 |
| B | `normal-diagnostic-20261205-113633` | WARN | S1:PASS S2:PASS S3:PASS S4:PASS S5:WARN S6:PASS S7:PASS S8:PASS | 79 | 5356 | 106 | 50 | 1/54/96 |
| C | `normal-diagnostic-20261205-113635` | WARN | S1:PASS S2:PASS S3:PASS S4:PASS S5:WARN S6:PASS S7:PASS S8:PASS | 41 | 6020 | 105 | 57 | 1/59/128 |
| D | `normal-diagnostic-20261205-113637` | WARN | S1:PASS S2:PASS S3:PASS S4:PASS S5:WARN S6:PASS S7:PASS S8:PASS | 9 | 1298 | 99 | 13 | 1/12/32 |
| E | `normal-diagnostic-20261205-113639` | WARN | S1:PASS S2:PASS S3:PASS S4:PASS S5:WARN S6:PASS S7:PASS S8:PASS | 28 | 1280 | 90 | 14 | 4/15/20 |
| G | `normal-diagnostic-20261205-113641` | WARN | S1:PASS S2:PASS S3:PASS S4:PASS S5:WARN S6:PASS S7:PASS S8:PASS | 68 | 8210 | 106 | 77 | 1/82/147 |
| I | `normal-diagnostic-20261205-113644` | WARN | S1:PASS S2:PASS S3:PASS S4:PASS S5:WARN S6:PASS S7:PASS S8:PASS | 56 | 2604 | 94 | 27 | 1/22/106 |
| K | `normal-diagnostic-20261205-113646` | WARN | S1:PASS S2:PASS S3:PASS S4:PASS S5:WARN S6:PASS S7:PASS S8:PASS | 56 | 15904 | 104 | 152 | 1/146/326 |

每月 TRIGGERED（`YYYYMM:笔数`，只列非零月；研究期 201801–202605）：

- **A**（合计 4788）：201711:1 201712:2 201801:9 201802:2 201803:11 201804:2 201805:6 201806:19 201807:31 201808:112 201809:13 201810:52 201811:36 201812:17 201901:33 201902:24 201903:31 201904:31 201905:91 201906:55 201907:48 201908:64 201909:34 201910:32 201911:55 201912:34 202001:38 202002:22 202003:86 202004:22 202005:6 202006:21 202007:123 202008:26 202009:66 202010:61 202011:79 202012:93 202101:53 202102:84 202103:48 202104:12 202105:79 202106:18 202107:38 202108:31 202109:128 202110:87 202111:13 202112:14 202201:69 202202:45 202203:85 202204:24 202205:36 202206:101 202207:87 202208:8 202209:30 202210:18 202211:43 202212:27 202301:26 202302:19 202303:83 202304:42 202305:51 202306:18 202307:60 202308:39 202309:70 202310:19 202311:53 202312:32 202401:25 202402:17 202403:81 202404:63 202405:63 202406:30 202407:63 202408:57 202409:109 202410:25 202411:26 202412:32 202501:68 202502:27 202503:53 202504:28 202505:46 202506:40 202507:112 202508:28 202509:35 202510:43 202511:51 202512:133 202601:118 202602:18 202603:165 202604:27 202605:27
  - 研究期内无零信号月
- **B**（合计 5356）：201706:1 201707:1 201708:1 201709:1 201711:2 201801:5 201802:2 201803:5 201804:3 201805:9 201806:8 201807:30 201808:35 201809:31 201810:37 201811:44 201812:36 201901:45 201902:22 201903:51 201904:51 201905:50 201906:43 201907:56 201908:64 201909:32 201910:41 201911:56 201912:46 202001:33 202002:38 202003:42 202004:34 202005:48 202006:28 202007:74 202008:62 202009:50 202010:45 202011:59 202012:69 202101:41 202102:37 202103:67 202104:60 202105:49 202106:56 202107:72 202108:45 202109:57 202110:41 202111:73 202112:59 202201:60 202202:43 202203:49 202204:45 202205:64 202206:76 202207:51 202208:38 202209:70 202210:57 202211:58 202212:80 202301:37 202302:56 202303:86 202304:50 202305:65 202306:42 202307:79 202308:69 202309:53 202310:48 202311:73 202312:63 202401:74 202402:42 202403:66 202404:68 202405:72 202406:67 202407:96 202408:62 202409:59 202410:47 202411:64 202412:59 202501:69 202502:55 202503:76 202504:74 202505:56 202506:59 202507:77 202508:73 202509:69 202510:70 202511:68 202512:74 202601:79 202602:31 202603:83 202604:60 202605:48
  - 研究期内无零信号月
- **C**（合计 6020）：201706:2 201707:2 201709:2 201710:1 201801:3 201802:4 201803:6 201804:1 201805:19 201806:13 201807:46 201808:41 201809:45 201810:49 201811:47 201812:66 201901:72 201902:32 201903:75 201904:52 201905:36 201906:51 201907:68 201908:62 201909:67 201910:67 201911:64 201912:72 202001:31 202002:24 202003:8 202004:27 202005:66 202006:81 202007:70 202008:65 202009:59 202010:46 202011:65 202012:43 202101:71 202102:32 202103:55 202104:99 202105:45 202106:67 202107:91 202108:69 202109:55 202110:14 202111:52 202112:117 202201:80 202202:42 202203:35 202204:102 202205:57 202206:59 202207:28 202208:103 202209:96 202210:78 202211:58 202212:65 202301:44 202302:75 202303:83 202304:38 202305:59 202306:70 202307:93 202308:58 202309:47 202310:62 202311:98 202312:85 202401:74 202402:43 202403:87 202404:57 202405:70 202406:60 202407:79 202408:50 202409:35 202410:52 202411:128 202412:101 202501:41 202502:74 202503:104 202504:48 202505:80 202506:75 202507:91 202508:56 202509:97 202510:36 202511:75 202512:66 202601:51 202602:28 202603:40 202604:114 202605:76
  - 研究期内无零信号月
- **D**（合计 1298）：201711:1 201803:3 201804:1 201805:2 201806:3 201807:10 201808:16 201809:14 201810:9 201811:11 201812:9 201901:9 201902:5 201903:7 201904:21 201905:9 201906:12 201907:12 201908:16 201909:9 201910:11 201911:11 201912:22 202001:10 202002:9 202003:11 202004:5 202005:8 202006:11 202007:14 202008:5 202009:13 202010:13 202011:8 202012:10 202101:4 202102:11 202103:6 202104:20 202105:12 202106:18 202107:8 202108:22 202109:14 202110:9 202111:11 202112:23 202201:11 202202:8 202203:9 202204:26 202205:8 202206:13 202208:11 202209:22 202210:17 202211:9 202212:19 202301:11 202302:14 202303:13 202304:10 202305:9 202306:9 202307:13 202308:18 202309:12 202310:12 202311:24 202312:11 202401:22 202402:17 202403:19 202404:8 202405:10 202406:12 202407:26 202408:13 202409:14 202410:6 202411:22 202412:26 202501:14 202502:9 202503:22 202504:12 202505:13 202506:22 202507:23 202508:20 202509:32 202510:12 202511:9 202512:22 202601:17 202602:7 202603:25 202604:14 202605:23
  - 研究期内零信号月：201801, 201802, 202207
- **E**（合计 1280）：201809:11 201810:11 201901:13 201903:10 201904:14 201905:15 201906:16 201907:15 201908:8 201909:18 201910:13 201911:15 201912:11 202001:7 202002:9 202003:8 202004:15 202005:14 202006:16 202007:16 202008:15 202009:15 202010:12 202011:20 202012:13 202101:15 202102:10 202103:19 202104:13 202105:13 202106:13 202107:16 202108:18 202109:16 202110:4 202111:15 202112:17 202201:15 202202:12 202203:8 202204:15 202205:16 202206:14 202207:8 202208:13 202209:14 202210:16 202211:16 202212:14 202301:14 202302:14 202303:15 202304:12 202305:15 202306:15 202307:13 202308:12 202309:10 202310:15 202311:16 202312:16 202401:19 202402:12 202403:16 202404:18 202405:14 202406:15 202407:17 202408:13 202409:17 202410:15 202411:16 202412:20 202501:10 202502:15 202503:20 202504:16 202505:15 202506:15 202507:17 202508:16 202509:16 202510:9 202511:16 202512:19 202601:16 202602:12 202603:18 202604:16 202605:15
  - 研究期内零信号月：201801, 201802, 201803, 201804, 201805, 201806, 201807, 201808, 201811, 201812, 201902
- **G**（合计 8210）：201706:1 201708:3 201709:3 201710:1 201711:2 201712:3 201802:3 201803:8 201804:5 201805:19 201806:15 201807:28 201808:66 201809:65 201810:52 201811:57 201812:66 201901:77 201902:55 201903:87 201904:69 201905:53 201906:58 201907:103 201908:85 201909:62 201910:59 201911:73 201912:82 202001:53 202002:61 202003:51 202004:64 202005:60 202006:78 202007:83 202008:84 202009:80 202010:72 202011:70 202012:89 202101:75 202102:70 202103:92 202104:118 202105:57 202106:121 202107:108 202108:135 202109:73 202110:44 202111:78 202112:117 202201:83 202202:57 202203:110 202204:108 202205:85 202206:79 202207:42 202208:147 202209:98 202210:68 202211:103 202212:98 202301:52 202302:102 202303:76 202304:79 202305:63 202306:112 202307:81 202308:105 202309:82 202310:78 202311:93 202312:95 202401:115 202402:80 202403:94 202404:92 202405:84 202406:92 202407:104 202408:84 202409:88 202410:105 202411:127 202412:110 202501:87 202502:100 202503:110 202504:96 202505:105 202506:101 202507:109 202508:118 202509:132 202510:59 202511:98 202512:101 202601:117 202602:92 202603:99 202604:104 202605:118
  - 研究期内零信号月：201801
- **I**（合计 2604）：201807:3 201808:8 201809:15 201810:15 201811:8 201812:4 201902:3 201903:28 201904:9 201905:5 201906:16 201907:40 201908:16 201909:5 201910:10 201911:32 201912:11 202001:1 202002:6 202003:9 202004:13 202005:23 202006:19 202007:68 202008:54 202009:24 202010:26 202011:55 202012:39 202101:7 202102:9 202103:27 202104:19 202105:6 202106:15 202107:32 202108:39 202109:12 202110:4 202111:22 202112:20 202201:6 202202:11 202203:32 202204:15 202205:28 202206:20 202207:23 202208:62 202209:44 202210:33 202211:60 202212:45 202301:8 202302:13 202303:28 202304:15 202305:21 202306:78 202307:106 202308:85 202309:52 202310:26 202311:53 202312:33 202401:19 202402:14 202403:18 202404:11 202405:14 202406:6 202407:36 202408:35 202409:33 202410:34 202411:85 202412:49 202501:5 202502:12 202503:42 202504:40 202505:28 202506:55 202507:62 202508:45 202509:41 202510:19 202511:48 202512:42 202601:16 202602:10 202603:36 202604:50 202605:25
  - 研究期内零信号月：201801, 201802, 201803, 201804, 201805, 201806, 201901
- **K**（合计 15904）：201709:7 201710:4 201711:3 201712:3 201801:1 201803:21 201804:12 201805:32 201806:25 201807:85 201808:109 201809:104 201810:105 201811:115 201812:97 201901:141 201902:92 201903:127 201904:157 201905:75 201906:133 201907:152 201908:161 201909:121 201910:178 201911:172 201912:138 202001:88 202002:39 202003:90 202004:90 202005:164 202006:167 202007:162 202008:80 202009:112 202010:145 202011:153 202012:125 202101:101 202102:133 202103:126 202104:295 202105:103 202106:251 202107:276 202108:319 202109:226 202110:65 202111:168 202112:309 202201:169 202202:121 202203:114 202204:173 202205:191 202206:192 202207:41 202208:264 202209:244 202210:186 202211:250 202212:165 202301:116 202302:192 202303:202 202304:115 202305:140 202306:222 202307:185 202308:253 202309:135 202310:106 202311:262 202312:194 202401:247 202402:153 202403:241 202404:132 202405:139 202406:171 202407:210 202408:147 202409:100 202410:129 202411:326 202412:315 202501:178 202502:197 202503:207 202504:103 202505:155 202506:121 202507:301 202508:258 202509:288 202510:143 202511:194 202512:200 202601:139 202602:128 202603:152 202604:171 202605:270
  - 研究期内零信号月：201802

结论：8 个策略的 sanity 均为 WARN（无 FAIL），TRIGGERED 全部 > 0（最小 D 1298 笔、最大 K 15904 笔），满足任务 4 c5 的验收条件（sanity 不为 FAIL 且每个策略 TRIGGERED > 0）。
WARN 的唯一来源是 S5（单一拒绝原因占比 > 80%）：A/B/C/G 为 `REJECT_RISK:SYSTEM_STATE:guard_halt_new`（账户回撤触发 HALT_NEW 后的保护性停开仓，影子账本仍在交易，S4 PASS），D/E/I/K 为 `IGNORE_OTHER_OWNER`（单策略运行时同品种持仓期间的反向/重复信号）。按 Q4 的漏斗排查：早期月份（2016–2018）零信号是因为交易池尚未建立（ACTIVE = 0，2018-07 起才有 ≥ 3 个 ACTIVE），不是冷启动缺陷（S3 PASS）。
注意：诊断运行只用于确认"有信号、数据与状态机正常"，不用于评价收益；这些策略是否可用由研究轮次（R-A 起）判定。

### 任务4 对照表

| 设计条目 | 代码位置 | 测试函数 |
| --- | --- | --- |
| §5.1 接口、warmup_bars、默认 on_day_end | `cta/strategies/base.py` | `tests/test_strategy_base.py`、`tests/test_engine_day_end.py` |
| §5.1 无品种白名单、warmed、全池 | `backtest/engine.py::_products_of/_owns`、`backtest/run.py` | `tests/test_engine_day_end.py::test_products_of_has_no_whitelist` |
| §5.1/§5.9 日终时点（term/regime 次日生效） | `backtest/engine.py::_run_day_end/_compute_term/term_value/regime_value` | `tests/test_engine_day_end.py::test_day_end_term_and_regime_apply_next_day`、`test_next_trading_day_matches_calendar` |
| §5.2 Regime/ADX | `cta/regime.py` | `tests/test_regime.py` |
| §5.3 策略 A | `cta/strategies/a_breakout.py` | `tests/test_strategy_a.py`（闸门、突破、量能/持仓、止损、冷却、H4 结算、截断/平移不变性） |
| §5.4 策略 B | `cta/strategies/b_pullback.py` | `tests/test_strategy_b.py` |
| §5.5 策略 C | `cta/strategies/c_squeeze.py` | `tests/test_strategy_c.py` |
| §5.6 策略 D | `cta/strategies/d_meanrev.py` | `tests/test_strategy_d.py` |
| §5.7 策略 E | `cta/strategies/e_xsmom.py` | `tests/test_strategy_e.py`（周排名、min_active、K 与绝对动量、换月日收益、1H 择时、2K 退出、截断/平移） |
| §5.8 策略 G + 阶梯止损 | `cta/strategies/g_ma_ladder.py`、`cta/stops.py` | `tests/test_strategy_g.py`（交叉窗口、动量门槛、ladder_step、平今延后、H4 边界、截断/平移）、`tests/test_stops.py::test_ladder_*` |
| §5.9 策略 I | `cta/strategies/i_carry.py` | `tests/test_strategy_i.py`（连击、有效期、回踩收回、ry/Regime 退出、截断/平移） |
| §5.10 策略 K | `cta/strategies/k_keltner_fade.py` | `tests/test_strategy_k.py`（假突破、收回、W 失效、env 两值、止盈/环境退出、平移） |
| §5.11 期限结构 F | `cta/data/term.py` | `tests/test_term.py` |
| §7.1 预热与样本边界 | `backtest/engine.py::_warmup_completion_day`、`_prepare` | `tests/test_warmup_boundary.py` |



## 2026-12-05 独立安全审查（00-排查）缺陷与修复

审查范围：A1~A4、B1~B15、C（P1~P34，scripts/audit.py X1~X10）。以下缺陷均已 CLOSED，
修复提交见 `progress/audits/AUDIT_20261205.md`；复现测试在 `tests/test_audit_fixes.py` 与
`tests/test_audit.py`。

| 编号 | 状态 | 问题 | 修复位置 | 复现测试 |
| --- | --- | --- | --- | --- |
| D-36 | CLOSED | Walk-Forward 折窗口取全部候选品种主连首日的最大值（最晚上市品种把研究窗口推后、退市品种把终点提前），违反 §3.10 第 6 条与 §7.1（P11）；全市场运行时折数为 0 | `backtest/run.py:research_window_days`（用 `ledger.data.research_start` 固定窗口） | `test_research_window_is_fixed_and_ignores_late_listings` |
| D-37 | CLOSED | 回测保证金率把当根成交价当作 `pre_settlement` 反算（§7.2 要求用快照的 margin 与 pre_settlement），历史价差被混入保证金率，规则 7 与交易池规则 2 口径不一致（P10） | `backtest/engine.py:_facts`、`_maybe_execute_roll` | `test_engine_margin_uses_snapshot_rate_not_bar_price` |
| D-38 | CLOSED | 开仓校验未使用 `E_ref`（`ArbitrationContext` 未传 `equity_ref`），且 `_equity_ref` 用上一日结算权益、晚一天，违反 §4.4/§4.5 与 C4 | `cta/portfolio.py:ArbitrationContext`、`backtest/engine.py:_snapshot/_equity_ref/_arbitrate` | `test_risk_context_receives_equity_ref`、`test_engine_equity_ref_comes_from_guard` |
| D-39 | CLOSED | 回测未执行 §4.3 月度相关对复核（`RiskContext.correlation_pairs` 恒为空），相关对限额失效 | `backtest/engine.py:_update_correlation`（月末复权日收益相关，作用于之后交易日） | `test_month_end_correlation_pairs_are_computed` |
| D-40 | CLOSED | 交易池规则 6 把任意 `high == low` 的 1H 当封板（缺"距涨跌停 ≤ 2 跳"），过度剔除与错误顺延（§4.2） | `backtest/engine.py:Market.locked_recent`、`_update_universe` | `test_locked_recent_requires_limit_distance` |
| D-41 | CLOSED | 交易池规则 7 只看当日是否有缺口/跳变，未回看 `data_clean_days`（20）日（§4.2） | `backtest/engine.py:_update_universe` | `test_rule7_looks_back_full_window_not_only_today` |
| D-42 | CLOSED | PRICE_SPIKE 熔断在回测中跳过了整个策略调用，平仓信号一并被吞（§4.8 只禁开仓） | `backtest/engine.py:_settle`（仍调用策略，只过滤 ENTRY） | `test_price_spike_blocks_entries_but_not_exits` |
| D-43 | CLOSED | 平今规避未集中执行：时间止损与未自行延后的策略退出可当日平仓（§4.6、§1.4 第 6 条） | `backtest/engine.py:_arbitrate/_submit_exit/_flush_deferred_exit` | `test_same_day_strategy_exit_is_deferred`；并修正 `test_single_uptrend_hand_calc` 的手算预期 |
| D-44 | CLOSED | 规则 13 附加"换月表 5 个交易日内"条件，OI 已交叉但换月表未切换时仍开旧合约（§4.5 第 13 条） | `backtest/engine.py:_compute_roll_block`（用 `select_next_contract` + OI 比） | `test_roll_block_uses_next_contract_oi_without_upcoming_switch` |
| D-45 | CLOSED | 规则 1 缺"非交割月前一个月"判定（§4.2） | `cta/universe.py:evaluate_snapshot`、`_month_before` | `test_rule1_excludes_month_before_delivery_even_if_more_than_30_days` |
| D-46 | CLOSED | 预热完成日忽略 `warmup_bars()` 的 `h4` 需求（§7.1、§5.1），H4 尺度策略可能被过早判为已预热 | `backtest/engine.py:_warmup_requirements` | `test_warmup_requirements_include_h4` |
| D-47 | CLOSED | `RollMap._traded` 读取换月价差样本时未传 `end`，实际读取越过 `data_end`（§7.1、S6） | `cta/data/roll.py`（`end` 贯穿 `_traded/gap_between_detail/gap_between/last_close_before`） | `test_roll_traded_series_respects_end`；X8 PASS |
| D-48 | CLOSED | `BacktestMarginSource` 在合约 `expire_datetime` 非数值或缺失时无法回退保证金率（`inf < inf` 永假） | `cta/universe.py:BacktestMarginSource._snapshot_rate` | `test_same_day_strategy_exit_is_deferred` 的运行前置（交易池规则 2 通过） |
| D-49 | CLOSED | `risk_period=h4` 的持仓在 1H 结算时把 1H ATR 传给 StopManager（吊灯线应使用 H4 ATR 且只在 H4 结算更新），导致吊灯过紧、过早离场（§4.6、C5） | `backtest/engine.py:_risk_atr_value/_h4_settled/_settle` | `test_risk_atr_uses_h4_and_updates_on_h4_settlement` |
| D-50 | CLOSED | 回测未执行 §4.5"成交后核对"（`margin_over_cap` 只定义未调用） | `backtest/engine.py:_apply_fill` | `test_engine_records_margin_over_cap_after_fill` |
| D-51 | CLOSED | `meta.scale_usage` 只有笔数占比，缺"实际使用尺度的时间占比"（§5.14、§7.3） | `backtest/engine.py:_snapshot/_scale_for`、`backtest/run.py`、`backtest/metrics.py` | `test_scale_usage_time_covers_every_trading_day` |
| D-52 | CLOSED | `backtest.run` 缺 `--config-dir`（计划 3 §二.8、计划 4 第 5 步的变体轮次无法运行） | `backtest/run.py:apply_variant_config/main/_write_run`（只允许 strategies.toml，meta 记录目录与 SHA256） | `test_apply_variant_config_only_strategies` |



机械复核（修复后）：pytest 512 passed；check_rules 违规 0 / PENDING 0 / 警告 0；

## 2026-12-05 研究轮次 R-A 前的工具缺陷 D-53

| 编号 | 状态 | 问题 | 修复位置 | 复现测试 |
| --- | --- | --- | --- | --- |
| D-53 | CLOSED | `scripts/diag_summary.py::core_regimes` 读取第二代配置中已不存在的 `universe.pool.core`（M 升级后只有 `benchmark`），诊断脚本一调用即 `AttributeError`，趋势年/震荡年分组无法计算（§7.4 第 6 条） | `scripts/diag_summary.py::core_regimes`（改用 `universe.candidate_products()`，动态集合、ACTIVE 的超集，不使用固定白名单，P15） | `tests/test_diag_summary.py::test_core_regimes_uses_candidate_products_not_pool_core` |

口径说明：引擎不导出每日 ACTIVE 品种名单，趋势年分类用"当日有复权日线的全部候选品种"（ACTIVE 的超集）
近似计算 `trend_share`；不使用固定品种白名单（设计 §7.10 P15），各轮次文档中同样写明。

verify_progress V1~V23 全 PASS；`scripts/audit.py --all` 结果见 `progress/audits/AUDIT_20261205.md`。

## 2026-12-05 研究轮次准备期间发现的运行目录并发缺陷 D-54

| 编号 | 状态 | 问题 | 修复位置 | 复现测试 |
| --- | --- | --- | --- | --- |
| D-54 | CLOSED | D-35 的 `unique_run_dir` 只做"先查后选"，运行目录直到运行结束才创建：多个进程在同一秒启动时都选中同一个目录名，后完成者覆盖先完成者的 `metrics.json`/`funnel.json`/`sanity.json`（本次 `diag4_A`、`diag4_B` 即写入同一 `runs/diag/normal-diagnostic-20261205-230441`，A 的结果被 B 覆盖） | `backtest/run.py::allocate_run_dir`（开始时以 `mkdir(exist_ok=False)` 原子抢占目录名，冲突改用 `-2`、`-3`……） | `tests/test_run_guard.py::test_allocate_run_dir_is_atomic` |

处理：被覆盖目录中 B 的结果已复制留档到 `runs/diag/normal-diagnostic-20261205-230441-Bcopy`；
该目录最终由最后完成的 G 写入（`round_freq` 输出 `progress/probe/round_freq_G_20261205.json`，
B 的输出见 `round_freq_B_20261205.json`）；A 的诊断在修复后单独重跑（`diag5_A`）。该修复改动了
`backtest/run.py`（决策范围），研究闸门因此失效，R-A 的正式运行与轮次判定须等使用者重新发送
`00-排查-独立安全审查.txt` 并取得 PASS。
机械复核：pytest **520 passed**（guard_run 900 s）。量化口径：P33（确定性/唯一目录）、§7.4 第 8 条；
不改变任何信号、成交、费用或判定门槛。


## 2026-12-06 独立安全审查（00-排查）缺陷与修复

审查范围：A1~A4、B1~B15、C（P1~P34）、`scripts/audit.py` X1~X10。以下四项在本轮发现，均为"设计已写明、代码未接入"的引擎侧状态同步缺陷。

| 编号 | 状态 | 问题 | 修复位置 | 复现测试 |
| --- | --- | --- | --- | --- |
| D-55 | CLOSED（50d4bc6） | 设计 §4.6「冷却期」未执行：`StopManager.in_cooldown/tick_cooldown` 从不被引擎调用，`RiskEngine` 第 3 项也无 (策略, 品种) 冷却判定，任何原因平仓后可立即再开仓 | `cta/stops.py:close/tick_cooldown/cooldown_pairs`；`cta/risk.py:OrderFacts.cooldown/check`；`cta/portfolio.py:_facts_for`；`backtest/engine.py:_step/_arbitrate` | `tests/test_engine.py::test_engine_enforces_strategy_cooldown` |
| D-56 | CLOSED（50d4bc6） | 设计 §4.5 第 10 条「保本后不再计入 Heat」未执行：引擎从未调用 `RiskEngine.mark_breakeven`，保本持仓继续占用 Heat，后续信号被过度拒绝 | `backtest/engine.py:_settle` | `tests/test_engine.py::test_breakeven_releases_heat` |
| D-57 | CLOSED（50d4bc6） | 设计 §4.5 第 3 条/§7.1「成交」：开仓放弃（跳空、贴板、封板）后未释放风控占用——`SimBroker.abandons` 未被消费、`RiskEngine.release` 从未调用，`state.pending` 永久保留该品种（此后该品种所有开仓被判 `pending`）、策略槽位与 Heat 幽灵占用，`stats.entry_abandon` 恒为 0 | `backtest/engine.py:_handle_roll_rejects/_release_abandoned` | `tests/test_engine.py::test_entry_abandon_releases_reservation` |
| D-58 | CLOSED（50d4bc6） | 设计 §7.1「资金与交易池」：换月新腿成交后 `state.used_margin` 与 `held.margin` 仍为旧合约保证金，总保证金上限（§4.5 第 8 项）用陈旧值判定 | `backtest/engine.py:_apply_fill/_update_roll_margin` | `tests/test_engine.py::test_roll_updates_margin_reservation` |

附注：`tests/test_engine.py::test_mark_to_market_state_updated_before_arbitration` 原以"每日连续入场"制造回撤；D-55 冷却期生效后该构造不再成立，改为跳空缺口构造，仍验证"同一根先盯市迁移、再仲裁"。


## 2026-12-06 研究阶段开场复核、研究闸门恢复与 R-A~R-G 预登记

- 机械复核（开场，HEAD=`9f63371`）：`pytest tests -q` **524 passed**（54.92 s，job `pytest_s1`，exit 0）；
  `check_rules` 违规 0 / PENDING 0 / 警告 0；`verify_progress` V1~V23 全 PASS，FAILURES 0。
- 研究闸门（0-总控 三.6 a）：`ledger.audit.verdict = PASS`（audit.head = `637c081`，2026-12-06），
  `git diff --name-only 637c081 HEAD -- future/cta future/backtest future/config/{settings,universe,strategies,costs}.toml future/scripts/audit.py` 为空 → 闸门通过；
  据此关闭 **B-AUDIT**（commit `f90d366`）。本次会话只改 progress/ 下的文档与 ledger，不触及决策范围。
- 预登记（各单独提交，`prereg_commit` 已入 ledger）：R-A `7464149`、R-B `e42c67b`、R-G `d28f9c4`。
  三份预登记的「预期笔数」来自 `--round diag --mode single` 的 `funnel.json` 信号计数（A 2724、B 2436、G 3747），
  未读取、未记录该诊断运行的任何盈亏指标。
- 运行与作业：首次 R-A wf（作业 `r_a_wf`，09:52 启动，超时 4 h）在 72 个品种规模下无法在超时前完成 12 折 × 3 尺度的
  样本内选择（首折 > 30 分钟），按规则页 K14 只按该作业 PID（12668 / 43424）结束，空的运行目录
  `runs/R-A/auto-wf-20261206-095220`（仅空 folds/）已删除；该次运行未产生任何结果、**不计试验**、`trials_used` 不变（27）。
  随即以 12 小时超时重启：作业 `r_a_wf2`（PID 40160，10:19:00 启动），日志 `logs/jobs/r_a_wf2.log`。
- 口径自查（本次涉及回测/量化）：P12（缓存键含 commit，运行期内不改 HEAD）；P23/Q4（结果反常先排查，见下）；
  P24（sanity 强制生成）；P30（未改任何指标或策略代码）；Q2（预热与样本边界由 `backtest/walkforward.py` 保证，未改动）。
- 观察（不改代码）：单策略诊断中 `REJECT_RISK:SYSTEM_STATE:guard_halt_new` 占被拒原因 86%~96%（A 自 2019 起长期 HALT_NEW），
  影子账本累计 R 未转正。这与设计 §4.7「HALT_NEW → CAUTION 需冷却满且影子期间累计 > 0R」一致，属策略无正期望时的
  保护性停开仓，不是缺陷；其后果是单策略轮次的样本外笔数会显著低于预登记预期（S8 < 0.6），判定时须按 Q4 写明此结论。


## 2026-12-06 17:25 R-A wf 两次作业中止与 D-59（回测准备阶段性能缺陷）

**现象**（作业记录与 `runs/R-A/auto-wf-20261206-101900/folds/` 时间戳）：

| 作业 | 启动 | 结果 |
| --- | --- | --- |
| `r_a_wf`（超时 4 h） | 10-06 09:52 | 60 分钟内连第 1 折都未完成，按 K14 以 PID 结束 |
| `r_a_wf2`（超时 12 h） | 10-06 10:19 | 到 17:15 完成 5/12 折；每折耗时 57.7 / 67.2 / 89.2 / 95.9 / 105.8 分钟，随折序号线性增长 |

按后 7 折同趋势外推，单个 wf 约需 **24 小时**，超过作业上限 12 小时（22:19 超时），届时结果全部作废；
因此 17:20 按 K14 以 PID（23872）结束 `r_a_wf2`。两次运行都未产出 `metrics.json` / `sanity.json`，**不计试验**，`trials_used` 仍为 27。

**根因**（代码核对，非猜测）：`BacktestEngine._prepare()`（`backtest/engine.py`）逐品种调用 `Market.signal_frame()` →
`RollMap.adjusted(product, "1h", E)`（`cta/data/roll.py`）。`RollMap._series_cache` 的键是 `(合约, 周期, end)`，
而每个样本内 run 都新建 `Engine → Market → RollMap`（缓存必然冷启动）；一次 `--scale auto` 的 wf 有 12 折 × 3 尺度 = **36 个
样本内 run**，每个 run 都要重新读取并前复权拼接 72 个品种的全部历史合约 CSV（约 72 × 35 个合约）。历史合约数随 `data_end`
增长，因此每折耗时递增。旁证：同一代码下单次 10 年诊断运行耗时 34.7 分钟（`diag5_A`：23:58:00 → 00:32:40），说明准备阶段占大头。

**同批观察**（仅诊断，不作判定）：已完成的 5 折样本内笔数为 49 / 40 / 27 / 33 / 19（每折 24 个月），
`is_calmar` 多数为负，逐折选中尺度 3 次保守、2 次激进。这与上一条的 HALT_NEW 保护性停开仓一致，
说明 R-A 的样本外笔数必然远低于预登记的 2724（S8 会 WARN），判定时须写明；但**结论仍须由正式运行给出**，不得用此推断判定。

**处理**：记 **D-59（OPEN，owner=ai）**——研究阶段的 wf 在 72 品种池上无法在作业上限内完成。
修复方向（不改任何数值口径）：① `RollMap` 的合约序列缓存改为按 `(合约, 周期)` 存全量、`end` 只在切片处生效；
② 一次 wf 内跨样本内 run 共享 `Market` / `RollMap` 缓存，避免 36 次冷启动。修复触及 `cta/data/roll.py` 与 `backtest/`
（**决策范围**），修好且测试全绿后，研究闸门会要求重新发送 `00-排查-独立安全审查.txt` 取得 PASS，才能继续研究运行。

**产物**：`runs/R-A/auto-wf-20261206-095220`（空目录）已删除；`runs/R-A/auto-wf-20261206-101900` 保留 `folds/fold_0..4.json`
（void，仅作性能证据，不进入 ledger、不参与任何判定）。



## 2026-12-06 18:20 D-59 修复与复核（wf 准备阶段性能缺陷）

**复现测试**（先写测试、修复前确认失败）：
- `tests/test_roll.py::test_series_cache_reused_across_ends`：同一 `RollMap` 用不同 `end` 调用 `adjusted`，
  修复前 `DCE.c2501` 被读 3 次 → 失败；
- `tests/test_roll.py::test_spliced_end_is_slice_of_full_series`：`spliced(end)` 必须等于全量结果按
  `trading_day ≤ end` 切片（修复前的 read-with-end 路径与它不一致）；
- `tests/test_roll.py::test_roll_gap_events_filtered_by_end`；
- `tests/test_engine.py::test_shared_roll_map_across_runs_reads_contract_once`：修复前 `run_backtest` 无 `roll`
  参数 → `TypeError`。
修复后 4 个新增测试全部通过（`tests/test_roll.py tests/test_engine.py` 41 passed）。

**修复内容**（不改任何数值口径）：
1. `RollMap._series_cache` 改为按 (合约, 周期) 缓存**全量**原始 K 线，`end` 只在 `_slice_end` 切片处生效；
   `_traded`、`rolls` 与新增的 `raw_series` 同口径。
2. `spliced` 与 `roll_gap_events` 按 (品种, 周期, end) 缓存（LRU 128），每次只构造 `trading_day ≤ end` 的
   拼接与换月价差；`adjusted` 仍逐次由二者重算——不读 `adjusted/` 缓存，锚点（E 之前最新一段 `adj = 0`）不变。
3. `Market` / `BacktestEngine` / `run_backtest` 增加可选 `roll=`；`execute_walkforward` 让一次 wf 的全部
   样本内 run 与样本外 run 共享同一 `RollMap`；`Market.real`、`contract_series`、`_oi_close` 改走
   `RollMap.raw_series`（同一缓存）。
4. `main_contract` / `on_daily_close` 仍直接读盘；写盘后丢弃该品种的派生缓存，避免覆盖其他进程的换月表更新。

**等价性核验（真实数据）**：用 `git archive 57a5d48` 生成修复前代码树，同一探针 `logs/tmp/probe_d59.py`
在两边各跑一次（c / rb / MA × end=20220531、20260529 的 `adjusted`、`spliced` 摘要、换月价差事件、
`Market.signal_frame`、`Market.real`、单品种空策略回测）。结果：`logs/tmp/d59_baseline.json` 与
`logs/tmp/d59_fixed.json` 全部键逐项相同（`diff_keys = []`）。

**性能核验（真实数据，77 个候选品种）** `logs/tmp/d59_perf.json`：

| 准备 | 耗时 | `store.load` 次数 |
| --- | --- | --- |
| 首个 run（新建 `RollMap`） | 198.28 s | 3247 |
| 第二个 run（复用同一 `RollMap`） | 70.95 s | **0** |
| 另一个 run（新建 `RollMap`，等价修复前） | 197.54 s | 3247 |

CSV 解析从"每个 run 一次"变为"每次 wf 一次"；复用缓存时准备阶段降到约 71 s（剩余为拼接切片、复权、
ATR/量能与缺口/跳变统计的纯计算）。按 12 折 × 3 尺度 + 样本外估算，单轮 wf 准备阶段约 40~50 分钟
（修复前实测 57.7~105.8 分钟/折且随折递增），可在 12 小时作业上限内完成；实际耗时以重跑 R-A 的结果为准。

**机械复核**：`pytest tests -q` → 528 passed（52.12 s）；`scripts/check_rules.py` → 违规 0 / PENDING 0 /
警告 0；`scripts/verify_progress.py` → V1~V23 全 PASS、FAILURES 0。

**设计一致性**：01-data.md §3.5 第 8 条（每次由原始数据重算、只用 `trading_day ≤ E` 的换月记录、E 之前
最新一段 `adj = 0`、不读 `adjusted/` 缓存）；§3.9 研究边界（`end` 切片）；05-backtest-rollout.md §7.1「数据」、
§7.4 第 2 条（逐折读取上限、样本外整段连续运行）均未改变。无设计变更（DC）。

**TqSdk 口径**：改动只在本地 CSV 数据层与回测准备路径，不新增 TqSdk 调用，K1~K16 不涉及。

**量化口径**：Q2（预热与样本边界）——拼接仍只用换月切段边界，`end` 切片与 `trade_start` 无关；
Q3 sanity 生成与 S1~S8 逻辑未改动；P12（fold 缓存键）未改动；P13/P24 不涉及。

**缺陷状态**：D-59 OPEN → CLOSED（修复提交 `662f963`、`564b7fb`）。
**研究成果影响**：两次中止的 wf 均无 `metrics.json`/`sanity.json`，不计试验；R-A 保持 in_progress，
`trials_used` 仍为 27。
**研究闸门**：本次改动触及决策范围（`cta/data/roll.py`、`backtest/engine.py`、`backtest/walkforward.py`），
按 0-总控 第三节第 6 条 a) 必须重新发送 `00-排查-独立安全审查.txt` 取得 PASS 后才能继续研究运行。

## 2026-12-06 D-60 独立审查发现并修复：D-59 的合约序列缓存读取越过 data_end

- **状态**：CLOSED（修复提交 `7460c3e`）。
- **现象**：`scripts/audit.py --all` 的 X8（数据边界，§7.3 S6）在真实数据上 FAIL：
  `读取越过 data_end：20260914 > 20260529`（`file_max_any = 20261204`）。即研究运行实际把
  `trading_day ∈ (20260529, 20261204]` 的原始 K 线读入内存，其中含留出集区间 `20260601–20261201`。
- **根因**：D-59 为提升 wf 性能，把 `RollMap._series()` 改为
  `self.store.load(contract, period)`（**不带 `end`**）全量读取具体合约 CSV 再在 `_slice_end` 处切片。
  计算仍只用 `trading_day ≤ end`，但**磁盘读取**越过了 `data_end`，违反设计 `01-data.md` §3.5 第 8 条
  「统一口径是为了保证数据读取不越过 `data_end`」与规则页 Q2；sanity S6 用 `stats["max_data_day"]`
  （取自切片后的 `_frames`）看不出该问题，只有 X8 用 `store.load` 观测才能发现。
- **复现（真实数据，直接复现 X8 观测）**：同一 `run_backtest(cfg, store, [], data_end=20260529, products=["c"])`，
  传入未限界的 `RollMap(store)`（修复前路径）时底层 `store.load` 最大返回交易日 = **20260714**；
  传入 `RollMap(store, read_end=20260529)`（修复后）时 = **20260529**。
  回归测试：`tests/test_roll.py::test_series_load_respects_read_end`（修复前 `RollMap(..., read_end=)` 不存在 → 失败）、
  `tests/test_engine.py::test_market_reads_do_not_cross_data_end`（修复前观测 max 越过 data_end → 失败）。
- **修复（只收紧读取边界，不改任何数值口径）**：
  1. `RollMap.__init__` 新增 `read_end`，`_series` 改为 `store.load(contract, period, end=self._read_end)`，
     缓存的原始 K 线在 `read_end` 处截止；
  2. `Market.__init__` 在未传入共享 `RollMap` 时用 `RollMap(store, read_end=self.end)`（= 本次运行 `data_end`）；
  3. `execute_walkforward` 的共享 `RollMap` 用 `read_end = max(折.oos_end)`（= 研究结束日），
     各 run 的计算仍按各自 `data_end` 切片。
- **影响**：不改变任何下单、撮合、绩效或指标口径；仅将「先全量读再切片」改为「按上限读再切片」。
  样本内各 run 的实际计算输入仍为 `trading_day ≤ 该 run 的 data_end`；共享缓存不会把未来 K 线喂给策略。
- **复检**：`pytest tests -q` **530 passed**；`check_rules` 违规 0/PENDING 0/警告 0；`verify_progress` V1~V23 全 PASS；
  修复后 `audit.py --all` X1~X10 全 PASS（见 `progress/audits/AUDIT_20261206.md` 第二轮）。
- **冻结文件**：`cta/data/roll.py` 在 §1.6 冻结清单内，但 `ledger.candidate.status = "none"`（无候选被冻结），
  按 4-策略研究第七节不触发「新候选」。
- **研究判定影响**：无。当前 `rounds[]` 无 run（R-A 仅 in_progress、无 `metrics.json`/`sanity.json`），
  `trials_used` 仍为 27；本次修复不影响任何已作出的 passed/conditional/failed/exhausted。


## 2026-12-06 19:05 开场复核（研究阶段，D-60 后的又一次全量自检）

- 环境：`check_environment.py` → ready，python 3.11.9，tqsdk 3.10.6，`module_path` 在 `future/.venv`。
- 工作区：`git status --short` 干净；HEAD `7ee6eb7`；无 running 后台作业。
- 研究闸门：`ledger.audit.verdict = PASS`（`audit.head = 7460c3e`），`git diff --name-only 7460c3e HEAD` 只含
  `progress/`（audit 报告、ledger、reviews）与 `runs/diag/audit-20261206-*`（诊断产物），**决策范围为空** → 闸门通过。
- 机械复核（第 1 条）：
  - `pytest tests -q`（job `open_pytest_1206`，900 s 上限）→ **530 passed in 66.36s**，0 failed、0 xfail。
  - `check_rules.py` → 违规 0 条，PENDING 0 条，警告 0 条。
  - `verify_progress.py` → V1~V23 全部 PASS，FAILURES 0。
  - → `ledger.last_green_commit = 7ee6eb7`。
- 设计一致性（第 2 条）：本轮未改代码，仅自检；D-60 后的冻结清单与 `FROZEN_FILES` 未变（V11 PASS）。
- TqSdk 口径（第 3 条）：本轮无 TqSdk 相关代码改动；K1~K16 静态检查 R1~R16 通过（check_rules 0 违规）。
- 量化口径（第 4 条）：无回测/数据/指标/策略/风控改动；`sanity.json` 强制生成与 X8 边界检查仍由 X1~X10 覆盖（上两轮 PASS）。
- 新缺陷：无。设计变更：无。作废研究判定：无。


## 2026-12-06 19:4x 任务 5 离线填充：D-61（告警脱敏正则）

- 背景：研究阶段等待 R-A wf 后台作业（`r_a_wf3_1206`）期间，按 4-策略研究 第三节第 8 条与
  0-总控 第三节第 6 条做「研究阶段允许的填充工作」——任务 5 的离线部分（5 号指令第二节 c1/c2/c4/c5 中不依赖凭据与候选的模块）。
- 本次交付：
  - `cta/state.py`：`StateStore`（`state.json` 原子写、写入前轮转 10 份备份、主文件损坏回退最近可解析备份、
    全部不可解析抛 `StateCorruptError`）与 `Journal`（设计 §6.3 的 8 张流水表、追加接口、`dump_table`/`count`）、
    `write_downtime`（离线区间写 `events` type=`DOWNTIME`）。测试 `tests/test_state.py`（18 项）。
  - `cta/alert.py`：`redact` 脱敏、`detect_channel`/`build_payload`（企业微信/钉钉/飞书/Telegram/通用）、
    `Dispatcher`（主备通道、指数退避 3 次、10 分钟同类型同品种去重、失败写 `events` `ALERT_FAIL`）、
    `Alerter`（内存队列 + 独立线程、非阻塞入队、`drain` 供 `--dry-run`）。测试 `tests/test_alert.py`（13 项）。
- **D-61（CLOSED）**：告警脱敏正则使用 `\b(password|...)\b`，遇到 `TQ_AUTH_PASSWORD=abc123` 这类带下划线前缀的
  变量名时 `\b` 不成立，明文未被替换（违反 K13「日志与告警中不含凭据」）。
  复现：`tests/test_alert.py::test_redact_masks_credentials_account_and_ip`（修复前 FAILED）。
  修复：去掉词边界、把模式改为 `(password|passwd|secret|token|auth_pass|auth_user)\s*[=:]\s*\S+`
  与 `(account_id|account|资金账号|账号)\s*[=:]\s*\S+`；修复后 `pytest tests/test_alert.py tests/test_state.py -q` 31 passed。
  修复提交见本条目的 `git log`（提交信息 `future: 任务5 告警模块（设计 6.4）`）。
- 机械复核：`pytest tests -q` **561 passed**（0 failed、0 xfail，61.31 s）；`check_rules.py` 0/0/0；
  `verify_progress.py` FAILURES 0。
- 未完成（保持 pending）：c2 仍需 §6.1 执行状态机、§6.2 换月执行、§6.3 启动对账与离线回放、§6.6 启动参数的测试；
  c4 `test_replay_parity`、c5 第二代工程项与 `test_app_clock`、c3（需 paper 阶段与凭据）。tasks."5" 状态不变（pending）。
- 量化口径：本次改动不涉及回测、指标、策略与风控口径（P1~P34 无影响）；不涉及 TqSdk 调用（K1~K16 无新增风险）。

- 后续交付（同一填充工作）：`cta/control.py`（`ControlFile` 原子写/读取/清除；`ControlHandler` 的 pause / resume /
  flatten / status 语义，`resume` 在 `LOCKED` 下仅 `paper`/`shadow` 允许人工复位、`live` 返回
  `resume_rejected_live_locked`）与 `scripts/ctl.py`（`pause|resume|flatten|status`，`status` 只读 `state.json`
  打印守卫状态、持仓数、ACTIVE 品种、在途意图数）。测试 `tests/test_control.py`（12 项）。
  `check_rules` 仍 0/0/0。


## 2026-12-06 任务5 订单执行状态机与换月两腿（设计 §6.1、§6.2，研究阶段填充工作）

- 背景：继续等待研究后台作业（`r_a_wf3_1206`，19:03 启动）期间做 5 号指令第二节的离线部分。
- 交付：`cta/execution.py`
  - `Executor`：`send_order`/`revoke_order` 网关协议（实盘由 `cta.broker.tq.TqBroker` 实现，模块内不出现
    `insert_order`/`cancel_order` 调用，满足 R12）；订单状态机 NEW→SENT→CANCELING→REPRICE→FILLED/ABANDONED；
    对手价 + 顺价跳数、按 `price_tick` 取整、夹涨跌停；开仓偏离 `abandon_dev_atr × ATR` 放弃；开仓超时撤单、
    确认后追价，共 3 次追价后放弃；止损与策略平仓不放弃；`FINISHED` 且 `volume_left > 0` 判未成交；
    撤单以柜台状态为准（超时不等于撤单）；封板时止损/平仓保持排队不撤单；确定性 `order_id` 与重启接管；
    SHFE/INE 今仓 `CLOSETODAY`；只有开仓报单/撤单计入 ORDER_RATE；`--dry-run` 不报单。
  - `RollExecutor`：`roll_plan` 生成的计划 → `StopManager.start_roll`（ROLLING）→ 旧腿平仓 → 风控复核 →
    新腿开仓（`ref` 与 `stop` 按 gap 换算）→ `StopManager.on_roll_filled` 平移价格；复核失败或新腿放弃 →
    `ROLL_ABORT` 只平不开。
  - 测试 `tests/test_execution.py`（24 项，替身 Gateway + 注入时钟，离线）。
- 机械复核：`pytest tests -q` **597 passed**（59.90 s）；`check_rules.py` 0 违规 / 0 PENDING / 0 警告；
  `verify_progress.py` FAILURES 0。环境：`.venv` Python 3.11.9、TqSdk 3.10.6。
- 设计一致性：§6.1 状态图与报价表逐行对应（超时 5/5/3 秒、追价 +1 跳、放弃条件、成交判定、平今平昨、
  幂等 order_id、封板排队、ORDER_RATE 范围）；§6.2 两腿、止损迁移（`entry/initial_stop/stop/mfe/mae/ladder_stop`
  平移、`r_price` 不变）、`ROLL_ABORT` 与 `StopManager` 现有实现一致。
- 量化口径：本次改动不触及回测引擎、指标与策略计算（P1~P34 无影响）。
- 未完成（保持 pending）：c2 仍需 §6.3 启动对账/离线回放的测试、§6.6 启动参数与 app 主循环测试；c4
  `test_replay_parity`；c5 第二代工程项与 `test_app_clock`；c1 依赖 `cta/broker/tq.py` 实现。`tasks."5"` 置为 in_progress。


## 2026-12-06 任务5 日报与周报（设计 §6.4；研究阶段填充工作）

- 背景：`r_a_wf3_1206` 仍在运行；继续 5 号指令第二节第 6 项（`cta/report.py`）。
- 交付：`cta/report.py`（纯逻辑，不导入 tqsdk）
  - `DailyInputs` / `PositionLine` / `TradeLine` / `Health`：日报输入口径，字段对应设计 §6.4 的
    “权益、净值、回撤、当日盈亏、持仓明细（品种、策略、方向、成本、止损、阶段、浮动 R）、当日成交、
    被拒信号数、交易池变化、系统健康（断线次数、最大延迟、内存）”。
  - `build_daily_report`：空仓与无成交日显式写“无持仓 / 无成交”，不留空白栏。
  - `build_weekly_report`：区间、期末权益与净值、周内最大回撤、周盈亏合计、成交与被拒信号合计、入池/出池去重。
  - 测试 `tests/test_report.py`（4 项）。
- **D-62（CLOSED）**：`cta/report.py` 文档字符串中出现 `progress/` 字样，违反规则页 R7（cta/ 不得引用进度文件）。
  发现方式：`scripts/check_rules.py` → `FAIL R7 cta/report.py:4`；修复：删除该措辞（内容不变）。修复后
  `check_rules` 0 违规 / 0 PENDING / 0 警告。
- 机械复核：`pytest tests -q` **620 passed**（59.19 s）；`check_rules` 0/0/0；`verify_progress` FAILURES 0。
- 设计一致性：日报/周报栏目与 §6.4 对齐；本模块不参与调度（15:30 与夜盘收盘 +15 分钟由 `cta/app.py` 调用）。
- TqSdk 口径：不涉及 TqSdk 调用（K1~K16 无新增风险）。
- 量化口径：不涉及回测、数据、指标、策略与风控计算（P1~P34 无影响）。


## 2026-12-06 任务5 TqSdk 账户适配层（设计 §2.1、§4.2、§6.1、§6.6；研究阶段填充工作）


- 背景：研究后台作业 `r_a_wf3_1206`（19:03 启动）仍在运行，按 0-总控 第三节第 6 条做任务 5 的离线填充工作。
- 交付：`cta/broker/tq.py`（全工程唯一下单/撤单与账户构造位置，规则页 K8、K9、K13）
  - `auth_from_env` / `build_account` / `open_api`：paper→`TqSim(init_balance=30000)`、shadow→`TqKq()`、
    live→`TqAccount(...)`；缺环境变量抛 `CredentialError`（只报变量名）；登录失败抛 `AccountLoginError`，
    不构造替代账户、错误信息不含密码（设计 §6.6“启动参数”）。
  - `TqBroker`：主连 `KQ.m@` 1H+1D 与具体合约 quote+1H 订阅，全部幂等（规则页 K2 `data_length=8000`、K3）；
    `current_contract` 取 `underlying_symbol`，为空即数据未就绪（K6）；`subscribe_day` 为 ACTIVE/WATCH/持仓
    补订阅具体合约，主力未就绪时留给 15:15 日终任务（设计 §6.6 主机配置第 5 条、§6.2）。
  - `send_order` 报单前断言：非 `KQ.`、`volume == 1`（约束 C2）、方向 ±1；`order_id` 由 `Executor` 传入并原样使用；
    `revoke_order` 走 `cancel_order`；报文均在下一次 `wait_update()` 发出（规则页 K8）。
  - `order_state` 把 `order.trade_records` 映射为 `TradeRecord`，`trading_day` 由注入的
    `trading_day_of`（`BarClock.trading_day_of`）换算，未注入时按北京时间自然日近似（报告注明）。
  - 保证金：`margin_source()` = `ScenarioMarginSource(TqScenario 试算 → QuoteMarginSource(quote.margin) 回退)`，
    试算合计限时 180 秒、超预算抛 `TimeoutError` 由回退路径告警 WARN（设计 §4.2、§6.6，规则页 K10）；
    `reset_scenario_budget()` 供 15:15 日终任务重新计时。
  - 测试 `tests/test_tq_broker.py`（19 项，`FakeApi`/`FakeScenario` 替身，离线，不建连接）。
- 机械复核：`pytest tests -q` **616 passed**（69.03 s）；`check_rules.py` 0 违规 / 0 PENDING / 0 警告；
  `verify_progress.py` V1~V23 PASS，FAILURES 0。
- 设计一致性：§6.6“启动参数”与“主机配置”逐条对应（`--frozen` 校验在 app，本模块只提供校验后的连接；
  订阅范围、data_length、TqScenario 限时、回退告警）；§6.1 报价与成交判定由 `Executor` 负责，本模块只做适配。
- TqSdk 口径：K2（8000/3600/86400）、K3（只订阅一次、`wait_update` 带 deadline）、K6（主连只看）、
  K8（`insert_order`/`cancel_order` 唯一位置、成交按 `volume_left`+`trade_records`）、K9（账户矩阵）、
  K10（`quote.margin` 是金额、`TqScenario` 只在日终）、K13（凭据只从环境变量、无字面量）、K16（单一会话）。
  已用 `inspect.signature` 核实：`insert_order(order_id=)`、`cancel_order`、`get_order(order_id=)`、
  `TqScenario(account=, positions=, init_balance=)`、`scenario_insert_order/scenario_get_account`。
- 量化口径：不涉及回测引擎、数据、指标、策略与风控计算（P1~P34 无影响）。
- 检查项状态：`tasks."5".checks.c1` 置 pass（pytest 全绿 + `insert_order`/`cancel_order` 仅出现在
  `cta/broker/tq.py`）；c2 仍缺 §6.3 启动对账/离线回放与 §6.6 启动参数（需 `cta/app.py`），c3 需 paper 阶段与凭据，
  c4 需 `test_replay_parity`，c5 需第二代工程项与 `test_app_clock`。`tasks."5"` 保持 in_progress。


## 2026-12-06 任务5 部署脚本与容器文件（设计 §6.3、§6.6；研究阶段填充工作）

- 背景：R-A 正式 wf 作业 `r_a_wf3_1206` 仍在后台（worker PID 50772，CPU 5467→5600 s），按 0-总控 第三节第 6 条做任务 5 离线填充。
- 交付：
  - `scripts/healthcheck.py`：读 `state/heartbeat`（JSON `time` 纳秒优先，缺失退回文件 `mtime`），超过 90 秒、
    缺失或时间在未来判不健康，退出码 0/1（设计 §6.6「守护与运维」）。
  - `scripts/export_journal.py`：`sqlite3.Connection.backup` 在线备份 `state/journal.sqlite` 到
    `state/journal-export-<时间戳>.sqlite`，源库只读打开，返回各表行数；不修改原始流水（设计 §6.3）。
  - `scripts/supervise.py`：子进程退出 10 秒后拉起；PID 分别写 `state/supervise.pid` 与 `state/app.pid`；
    `state/stop.flag` 出现时结束自己启动的子进程并正常退出；只操作自身子进程（规则页 K14）。
  - `Dockerfile`、`docker-compose.yml`、`.env.example`：按设计 §6.6 逐行落地（`python:3.11-slim`、`TZ=Asia/Shanghai`、
    `USER trader`、`restart: unless-stopped`、`mem_limit: 2g`、healthcheck 30 s、日志 10m×5、`config` 只读挂载）。
- 测试 `tests/test_deploy.py`（13 项，离线）：心跳缺失/新鲜/过期/未来四种判定与 CLI 退出码；流水快照行数与源库保留、
  源库缺失报错；守护进程「已有 stop.flag 不启动」「子进程写 stop.flag 后不再拉起」「退出后按 max_restarts 重启」与
  CLI 缺命令返回 2；Dockerfile/compose/.env.example 与设计逐项比对（凭据行必须为空，规则页 K13）。
- 机械复核：`pytest tests -q` **633 passed**（70.74 s，作业 `task5_deploy_test`，exit 0）；
  `check_rules.py` 违规 0 / PENDING 0 / 警告 0；`verify_progress.py` V1~V23 PASS、FAILURES 0。
- 设计一致性：§6.6 部署方案（Dockerfile、compose、守护与运维、启动参数所需的环境变量）逐条对应；
  §6.3 存储与备份口径一致（state/ 为运行时可写目录，导出不改原件）。
- TqSdk 口径：本模块不连接 TqSdk（K1~K16 无新增风险面）；K13 由 `.env.example` 空值与测试双重保障。
- 量化口径：不涉及回测、数据、指标、策略与风控计算（P1~P34 无影响）。
- 检查项状态：`tasks."5".checks.c2` 仍需 `cta/app.py`（§6.1/§6.2/§6.3 启动对账、§6.6 启动参数）与对照表；
  c4 需 `test_replay_parity`；c5 需 `test_app_clock` 与订阅范围/TqScenario 限时用例。`tasks."5"` 保持 in_progress。


## 2026-12-06 21:30 D-63（OPEN，性能）：Walk-Forward 样本内运行未限定预热窗口，每折从数据起点全量重放

- 现象：R-A 正式 wf（`r_a_wf3_1206`）第 0 折 19:03:40→20:48:37 耗时 6,297 s，按此速率 12 折 + 连续样本外约需 50–60 h，
  远超作业 12 h 上限。
- 证据（本次实测，脚本在 `logs/tmp/`，只读）：
  - `backtest/walkforward.py:290-299` 的样本内调用只传 `data_end=fold.is_end, trade_start=fold.is_start`，
    **未传 `history_start`**；`BacktestEngine._prepare` 在 `history_start is None` 时保留数据起点（2016-02-15）以来的
    全部 1H 行并全部进入事件时间线，`trade_start` 之前的 K 线只丢弃信号、仍逐根推进。
  - 品种·根计数（`data/adjusted/1h/*.csv` 实测）：fold 0 样本内（2016-02-15–2019-12-31）148,544 根/尺度、
    fold 11（2016-02-15–2025-06-30）651,199 根/尺度；每折 3 个尺度。
  - 折算：fold 0 = 3 × 148,544 品种·根 / 6,297 s ≈ **14 ms/品种·根**；fold 11 单折 ≈ 3 × 651,199 × 14 ms ≈ 7.6 h。
  - 分项实测（`logs/tmp/timing_out.txt`）：RollMap 构建 ≈ 0 s（D-59 缓存已生效）、每次 run 的 77 品种数据准备 55.6 s
    （×37 次 ≈ 34 min，占比很小）、1 个月 77 品种运行 66.3 s（0.39 s/时间步）。
- 结论：慢在"36 次样本内回测各自从 2016 年重放整段历史 × 逐根 Python/pandas 开销"，不是数据 I/O。
  设计 §7.1 只要求 `history_start` 覆盖预热窗口；样本内运行不需要 4–10 年历史，样本外（R-H/最终 OOS）才需要。
- 修复方向（**未实施**）：`execute_walkforward` 的样本内调用传入 `history_start = fold.is_start` 前 N 个交易日
  （N 取全部启用策略与池统计的最大预热长度 + 余量，引擎已有 `_warmup_requirements` 可复用），预计单折降至 ~1 h，
  全程 ~14 h（样本外 OOS 仍按设计从数据起点预热，约 3 h 不变）。需先写"预热窗口截断后样本内指标逐项不变"的测试。
- 阻塞：修改 `backtest/` 属决策范围 → 研究闸门要求重新发 `00-排查-独立安全审查.txt` 取得 PASS 后才能重跑；
  当前作业若被杀，未产出 `metrics.json`/`sanity.json` 的运行不计试验（同 D-59 的两次中止）。
- 状态：OPEN（owner=ai，待使用者决定是否现在修）；不影响任何已判定的研究结果（尚无 run 被判定）。


## 2026-12-06 23:20 D-63 / D-64 修复（wf 速度：预热窗口 + 序列缓存抖动）

- 处理：按使用者要求先停掉旧作业 `r_a_wf3_1206`（22:12，按 state/jobs 记录的 PID 结束整棵进程树，K14），
  再修复两项性能缺陷；旧跑仅完成 fold_0、未产出 metrics/sanity，不计试验（trials_used 仍 27），
  其缓存因代码变更（缓存键含提交号）不会再被复用。
- **D-64（CLOSED）根因（profile 实证）**：`cta/data/roll.py` 的 `RollMap._series` 缓存上限沿用 `cache_size=64`，
  77 品种 × 数十合约的访问集合远超 64 → 逐日缓存抖动、反复解析 CSV。一个月/77 品种窗口实测：
  `store.load` 被调用 **27,123 次、累计 82.9 s（占总 90 s 的 92%）**（`logs/tmp/profile2_out.txt`）。
  修复：`_series_cache_size = max(cache_size, 4096)`、`_frame_cache_size` 128 → 512（`cta/data/roll.py`）。
- **D-64 附带（CLOSED）**：`_update_universe` / `locked_recent` / `_atr_at` / `_main_at` 改为缓存的 numpy 视图
  （`Market.splice_arrays` / `splice_day_bounds` / `daily_arrays` / `daily_days`），不再每天为每个品种重建整表切片；
  合约元数据与 `BacktestMarginSource` 只构造一次。等价性：`tests/test_engine_universe_fastpath.py`
  （真实数据、rb/c、6 个交易日，`locked_recent`/`_atr_at`/`_main_at` 与旧 pandas 口径逐项相同）。
- **D-63（CLOSED）**：`backtest/walkforward.py` 的样本内运行未传 `history_start` → 每折从 2016-02 全量重放。
  修复：`execute_walkforward(..., is_warmup_days=130)`，样本内运行传
  `history_start = warmup_start(fold.is_start, calendar, 130)`（设计 §7.1 预热要求 1D 120 日 + 10 日缓冲；
  样本外仍从数据起点预热）；预热天数计入缓存键。测试：`tests/test_walkforward_warmup.py`（3 项，含真实数据
  `_warmup_day ≤ trade_start`）。
- 效果（同一 1 个月 / 77 品种窗口，`logs/tmp/stage_timing_out5.txt`）：run 45.2 s → **14.1 s**；
  `store.load` 27,123 次 → 3,394 次。按此速率估算：24 个月样本内 ≈ 5.6 min/尺度 + 每次 run 准备 ~45 s，
  12 折 × 3 尺度 ≈ **4–5 h**，样本外 ≈ 20 min（修复前实测第 0 折 1.75 h、推算全程 50–60 h）。
- 机械复核：`pytest tests -q` **639 passed**（204.55 s）；`check_rules` 0/0/0；`verify_progress` FAILURES 0。
- 说明：本条目与随后的 00 审查在同一会话内按使用者要求执行；审查结论另见 `progress/audits/`。

- 单折实测（新代码，`logs/jobs/timing_fold0.log`）：fold 0 样本内窗口（2018-01-16–2019-12-31，77 品种，normal 尺度）
  墙钟 **223.4 s**、成交 **43** 笔；旧跑 `fold_0.json` 记录的 `is_trades_by_scale.normal = 43` 与之相同
  —— 有界预热窗口未改变该折该尺度的成交集合规模。按此速率估算 R-A 全程（12 折 × 3 尺度 + 样本外）约 **3–4 h**。

## 2026-12-06 23:30 开场机械复核（research 阶段，R-A 启动前）

| 命令 | 结果 |
| --- | --- |
| `scripts/guard_run.py --timeout 900 -- .venv/Scripts/python.exe -m pytest tests -q` | `639 passed in 189.84s`（exit 0） |
| `.venv/Scripts/python.exe scripts/check_rules.py` | `违规 0 条，PENDING 0 条，警告 0 条`（exit 0） |
| `.venv/Scripts/python.exe scripts/verify_progress.py` | `V1~V23 全 PASS，FAILURES 0`（exit 0） |

- 环境：Python 3.11.9、TqSdk 3.10.6（module_path 在 `future/.venv`），`check_environment.py` = ready。
- 非缺陷排查（重复现象）：不加 `PYTHONUTF8=1` / `PYTHONIOENCODING=utf-8` 运行 pytest 时，
  `tests/test_check_rules.py`、`tests/test_verify_progress.py`、`tests/test_net_preflight.py`
  共 40 项失败，根因是子进程以 GBK 输出中文、测试以 utf-8 解码（`UnicodeDecodeError` →
  `proc.stdout = None` → `TypeError`）。同一测试在带 UTF-8 环境时全绿；结论：环境问题，不计缺陷，
  按规则页第六节第 1 条处理（与 2026-12-03 记录一致）。
- 研究闸门复核：`audit.head = 1811f0c` → HEAD `9d4a5d1` 的差异仅 `progress/` 文档，决策范围为空；
  HEAD 现为 `07cac31`（只新增 runs/ 产物），决策范围仍为空。
- 量化口径自查（本次未改代码，仅启动运行）：Q2 预热与样本边界由 `execute_walkforward` 的
  `history_start = warmup_start(fold.is_start, calendar, 130)` 与样本外整段连续运行保证（D-63 修复版）；
  Q3 sanity 由 `backtest/sanity.py` 在运行结束时生成（S8 使用预登记 `预期笔数：2724`）；
  P12 缓存键 = 代码提交 + 配置哈希 + 数据清单哈希（S7 校验，本次为新目录、无旧缓存）。
  未涉及策略、风控、指标代码改动。

## 2026-12-06 23:52 D-65（CLOSED）：wf 的 S7 缓存键口径不一致，任何 wf 的 sanity 都会 FAIL

- **状态**：CLOSED（修复提交 `dffaa47`；R-A 正式 wf 在修复前被中止，不计试验）。
- **发现**：启动 R-A 正式 wf（`r_a_wf_1206d`）后核对 `backtest/run.py` 的 S7 期望键计算，发现与写折文件的口径不同。
- **根因**：`backtest/walkforward.py::execute_walkforward` 写进 `folds/fold_*.json` 的缓存键是
  `sha256(f"{compute_cache_key(...)}:is_warm={130}")`（D-63 加入样本内预热天数），
  而 `backtest/run.py` 在运行结束时用 `compute_cache_key(...)`（**无预热后缀**）作为期望键，
  `backtest/sanity.py::evaluate_run` 的 S7 逐条比较两者 → 对任何带折文件的 wf 运行必然判 FAIL，
  整次运行无效（规则页 Q3）。D-63 修复后没有 wf 跑到结束，所以一直未暴露。
- **复现（修复前，`logs/tmp/repro_d65.py` → `logs/tmp/repro_d65_out.txt`）**：
  最小 wf 的 `fold_0.json` `cache_key = ff336041…2e6195`，run.py 期望键 `b0c94d5c…eae3c95`，`match = False`。
- **修复**：新增 `backtest/walkforward.py::fold_cache_key(cfg, store, products, is_warmup_days)`
  作为唯一口径；`execute_walkforward` 与 `backtest/run.py::collect_fold_cache` 都用它。
  新增 `tests/test_fold_cache_key.py`：折文件键 == `fold_cache_key`、刚产出的折文件 S7 判 PASS、
  真正陈旧的键仍判 FAIL（修复没有把检查放宽成永真）。
- **复核**：`pytest tests -q`（经 `job.py`，带 UTF-8 环境）见下方机械复核；`check_rules` 0/0/0；
  `verify_progress` FAILURES 0。
- **对研究的影响**：被中止的 `r_a_wf_1206d`（23:36:38–23:45，PID 35524 进程树按 K14 结束）只有空 `folds/`，
  没有 `metrics.json`/`sanity.json` → 不计试验，`trials_used` 仍为 27，R-A 未判定、未作废旧结果。
- **研究闸门**：修复触及决策范围（`backtest/run.py`、`backtest/walkforward.py`）→ 必须重新发送
  `00-排查-独立安全审查.txt` 取得 PASS 后才能运行 R-A。
- **附带运维要求（不是缺陷）**：缓存键含当前提交号（设计 §7.10 P12），因此 **wf 运行期间不得提交任何代码**；
  本次即因会话内提交导致 HEAD 变化（`9d4a5d1` → `8d55da8`），即便 D-65 不存在也会让 S7 不一致。
  今后启动 wf 后到作业结束前，只允许读取与等待，提交放到运行完成之后。

## 2026-12-07 07:22 D-66（CLOSED）：真实数据预热测试超过 pytest 单测 120 s 上限，A2 全量运行超时

- **现象**：00-排查 A2（`pytest tests -q`，作业 `audit1207_pytest`）在
  `tests/test_walkforward_warmup.py::test_warmup_window_satisfies_design_warmup` 触发 pytest-timeout（120 s），
  进程以退出码 1 结束且没有测试汇总。单跑该文件 3 项 79.9 s，其中该用例 78.9 s；全量运行叠加负载后越线。
- **根因**：`BacktestEngine.__init__` 已调用 `_prepare()` 计算 `_warmup_day`（`backtest/engine.py:687`），
  测试却额外执行整段 `engine.run()`，把 130 个预热交易日 + 3 个月样本逐根重放（约 1,700 品种·根），
  对断言没有贡献。
- **修复**（提交 `a484c91`）：`tests/test_walkforward_warmup.py::test_warmup_window_satisfies_design_warmup`
  不再调用 `run()`，直接用构造后的 `_warmup_day` 断言 ≤ `trade_start`；同时新增
  `test_is_warmup_window_covers_all_strategy_requirements`（DC-12 的守卫）。修复后该文件 4 项 33 s
  （该用例 29.7 s）、全量 643 passed（117.93 s）。
- **影响**：仅测试耗时，不涉及决策代码或已有研究结果；断言未放宽（仍是 `_warmup_day ≤ trade_start`，
  使用相同真实数据 rb/c 与相同窗口），也没有改 pytest 的 120 s 上限。

## 2026-12-07 07:29 D-67（CLOSED）：scripts/audit.py 的 X7 未真正覆盖"缓存复用"，X2 用根数下标代替交易日数

- **X7 问题**：旧实现把两次运行写进两个不同目录并显式传入 `cache_key`，因此不存在"同一目录里复用旧折"
  的场景；断言只证明配置哈希变化与折文件记录了给定键，无法证明 P12 要求的"修改参数后 fold 缓存不得被复用"。
- **X7 修复**（提交 `a484c91`）：两次 `execute_walkforward` 写入**同一目录**（`resume=True`），第二次用
  改变 `liq_active` 的配置与不同键；折文件必须记录新键（若复用了旧折，文件仍是旧键，检查失败）。
  同时断言生产默认键 `fold_cache_key(cfg)` ≠ `fold_cache_key(cfg2)`（含样本内预热天数）。
  单独运行 `scripts/audit.py --checks X7` → PASS（64.6 s）。
- **X2 问题**：判断"数据可用起点足够早"时用 1H 行下标与 `need_days`（交易日）比较；每交易日 3~7 根，
  下标会高估可用天数，对短历史品种可能误报 NaN。
- **X2 修复**：改用 `np.unique(frame_days[:index]).size`（真实可用交易日数）与 `need_days` 比较，
  按设计 §7.1 跳过起点不足的样本。
- **影响**：只改审查工具，不涉及决策代码与已有运行。

## 2026-12-07 07:40 D-68（CLOSED，设计变更 DC-12）：样本内 WF 的 history_start 与设计 §7.1 原文不一致

- **问题**：设计 §7.1 原文要求样本内选尺度 `history_start = 数据最早交易日`；
  `backtest/walkforward.py::execute_walkforward` 自 D-63 起使用 `warmup_start(fold.is_start, calendar, 130)`
  （有界预热窗口），而 `decisions.md` 当时没有对应设计变更。代码与设计文本不一致，B13 不能判"一致"。
- **量化核对**：全部策略全尺度 `warmup_bars()` 实测最大 1d 120、h4 200（≈67 日）、1h 300（≈43 日）；
  引擎 `_warmup_requirements` 另含 Regime EMA60+5=65、流动性 20、相关性 60，故最大需求 120 个交易日，
  130 = 120 + 10 缓冲。
- **处理**（提交 `a484c91`）：按规则页第五节第 4 条做设计变更 **DC-12**，§7.1 写明样本内有界预热窗口、
  "≥ 全部策略与池统计最大预热需求 + 10 个交易日"的约束，样本外仍从数据最早交易日预热；不放松预热
  充分性与 §7.5 门槛。新增 `test_is_warmup_window_covers_all_strategy_requirements` 把窗口与
  `warmup_bars()` 绑定，未来策略预热需求增大时测试失败、必须同步扩窗。
- **影响**：不改运行结果；被中止的 R-A wf 仍不计试验（`trials_used = 27`），无已判定轮次需要作废。


## 2026-12-07 20:06 开场机械复核（研究阶段，D-65/D-66/D-67/D-68 与审查 PASS 之后）

- 环境：`check_environment.py` → ready（Python 3.11.9、TqSdk 3.10.6，module_path 在 future/.venv）；
  凭据 TQ_AUTH_USER / TQ_AUTH_PASSWORD 可用（只检测存在性，未打印）。
- HEAD = `2559b0c` ≠ `last_green_commit = f327977` 且工作区干净 → 按 0-总控 第二节第 7 条全量重跑：
  - `pytest tests -q`（job.py `check_pytest_1207`，900 s 上限）→ **643 passed**，111.47 s，0 failed / 0 xfail；
  - `scripts/check_rules.py` → 违规 0 / PENDING 0 / 警告 0；
  - `scripts/verify_progress.py` → V1~V23 全部 PASS，FAILURES 0。
- 研究闸门（0-总控 第三节第 6 条 a）：`audit.verdict = PASS`（`audit.head = a484c91`）；
  `git diff --name-only a484c91 HEAD` 仅 `progress/`（审计报告、ledger、log、reviews）与
  `runs/diag/audit-20261207-073957/` 两份报告 → 决策范围为空 → 闸门通过，R-A 可重跑。
- 结论：无新缺陷；`last_green_commit` 更新为 `2559b0c`。


## 2026-12-08 02:05 研究阶段：R-A 正式 wf 结果接收 → 作废（D-69）与设计变更 DC-13

- 开场检查：北京时间 01:33:40（不在 K12 的 18:55–19:35 运维窗口）；`check_environment.py` → ready
  （Python 3.11.9、TqSdk 3.10.6，module_path 在 `future/.venv`）；凭据 TQ_AUTH_USER / TQ_AUTH_PASSWORD 可用
  （只判存在性，未打印）。`git -C future status --short` 只有上一会话遗留的未跟踪产物
  `runs/R-A/auto-wf-20261207-200839/` → 原样提交 `5bed6a8`（`future: 接收未提交改动（r_a_wf_1207 作业输出）`），
  未覆盖、未丢弃；`progress/approvals/` 无改动。
- 后台作业：`job.py status` → `r_a_wf_1207` 已 done（exit 0；2026-12-07 20:08:38 → 2026-12-08 00:09:47）。
  按 0-总控 第二节第 6 条接收结果并写入 `ledger.research.rounds[0].runs`（R-A，gen=2，trials=3，
  `trials_used` 27 → 30）。
- 机械复核（HEAD `5bed6a8` ≠ `last_green_commit` `2559b0c`，按 0-总控 第二节第 7 条全量重跑）：

| 命令 | 结果 |
| --- | --- |
| `pytest tests -q`（job `checks_1208`，shell 未设 UTF-8） | `40 failed, 603 passed`——已知假失败（子进程中文输出 GBK、测试按 utf-8 解码；与 2026-12-03/12-06/12-07 记录一致），非缺陷 |
| `pytest tests -q`（`PYTHONUTF8=1`/`PYTHONIOENCODING=utf-8`，job `checks_1208c`，900 s） | **647 passed**（140.86 s，0 failed / 0 xfail） |
| `scripts/check_rules.py` | 违规 0 条，PENDING 0 条，警告 0 条 |
| `scripts/verify_progress.py` | V1~V23 全部 PASS，FAILURES 0 |

- **D-69（CLOSED，设计变更 DC-13）**：sanity S3 的冷启动口径按「每折」判定，与 §7.1「样本外整段连续运行、
  折边界只切换尺度、不重置状态」矛盾：折边界是人为切点，单策略在保守尺度下 40 个交易日无信号属正常分布，
  逐折口径会产生假告警并把整次运行判为无效。
  - 复现（真实运行）：`runs/R-A/auto-wf-20261207-200839/sanity.json` → `verdict=FAIL`，唯一 FAIL 项
    S3「折6:首信号+49日/ACTIVE 26」。同一次运行的漏斗显示：样本外首笔 TRIGGERED 在 `20200103`
    （距 `trade_start` `20200102` 仅 1 个交易日）；逐折首笔距离 = +1/+8/+1/+0/+12/+0/+49/+0/+1/+0/+1/+0，
    折内 TRIGGERED 合计 = 936/88/49/1395/36/26/23/23/1473/1708/1508/429；折 6 为 conservative 尺度
    （该折样本内笔数 conservative 5 / normal 17 / aggressive 36）。统计脚本 `logs/tmp/diag_ra_1208b.py`
    → `logs/tmp/diag_ra_1208b.txt`；修复后口径对同一运行的重算（S3 PASS）作为证据落档
    `progress/probe/sanity_recheck_20261208.json`（**只作证据，不改变本运行的作废状态**）。
  - 修复：`backtest/sanity.py` 的 S3 判定改为「样本外首笔 TRIGGERED 距 `trade_start` > 40 个交易日
    且同期 ACTIVE ≥ 3」，逐折首笔距离改为报告指标；同时新增更严条件「某折整折 TRIGGERED = 0 而其他折
    TRIGGERED ≥ 10，且该折起点起 40 个交易日窗口内 ACTIVE ≥ 3」判 FAIL（对应 §7.4 第 11 条的反常特征）。
    `tests/test_sanity.py` 新增 4 项（后折稀疏 PASS、样本外起点稀疏 FAIL、整折零信号 FAIL、窗口内池子未建立 PASS），
    原 D-34 回归（同期 ACTIVE 只看 40 日窗口）保留。
  - 设计变更 **DC-13** 写入 `progress/decisions.md`，`design/05-backtest-rollout.md` §7.3 的 S3 行同步更新；
    §7.4、§7.5 的收益/风险判据与门槛未改动，规则页第四节不可变约束未触及。
  - 影响：本次运行按规则页 Q3 判无效（`void = D-69`，仍计 3 次试验，`trials_used = 30`），
    不得据此判定 R-A 为 passed / failed / exhausted。
- 设计一致性：S3 行与 `backtest/sanity.py` 实现逐条对应（40 日阈值、ACTIVE ≥ 3、窗口取起点起 40 个交易日、
  整折零信号条件、逐折值只进报告）；`scripts/audit.py` 的 X 检查只用 S4，不受影响；`verify_progress` V20
  仍要求已判定运行的 sanity ≠ FAIL（本运行 `pass = null`，按作废处理）。
- TqSdk 口径：本次改动不涉及 TqSdk 调用与取数（K1~K16 无新增风险面；本会话未联网）。
- 量化口径：Q2 预热与样本边界未改动（本运行 S1 PASS：68 个品种、最长无效连续交易日 < 20；S6 PASS：
  最大 K 线交易日 20251231 ≤ data_end 20260529）；Q3 按要求把 FAIL 运行作废并记缺陷；Q4 的 S8 排查结论
  写入 `progress/rounds/R-A.md` §10——账户 2020-03-09 CAUTION、2020-06-17 进入 HALT_NEW（回撤 13.33%），
  此后 1414 个交易日未恢复（影子累计 R 未转正，按 §4.7 属保护性停开仓；`tests/test_guard.py::
  test_halt_recovery_requires_positive_shadow_r` 覆盖恢复迁移），且逐折 9/12 使用 conservative 尺度导致信号稀疏，
  未发现数据、引擎或状态机缺陷；P1（预热）由 S1 与逐折首笔距离排除，P2（HALT_NEW 恢复）由 S4 与上述测试覆盖。
- 数字核对：本条目数字均来自 `runs/R-A/auto-wf-20261207-200839/` 下的 `sanity.json`、`meta.json`、
  `metrics.json`、`funnel.json`、`folds/oos.json` 与 `logs/tmp/diag_ra_1208b.txt`；ledger.runs 的 metrics
  与 `metrics.json.summary` 一致（V3 PASS）。
- 研究闸门：本次修改 `backtest/sanity.py`（决策范围）→ 闸门失效，需重新发送 `00-排查-独立安全审查.txt`
  取得 PASS 后才能重跑 R-A；已登记 blocker `B-AUDIT-D69`（owner=user）。


## 2026-12-08 08:00 独立审查（00）：D-70（S3 样本外起点）与 D-71（X4 退化）

- 开场：环境 ready（Python 3.11.9 / TqSdk 3.10.6，module_path 在 future/.venv）；schema 2、migration.done = true；
  stage = research；未联网、未下单、未跑计试验回测（仅 kind=diagnostic、trials=0 的 audit.py）。
- 机械复核（修复后）：`pytest tests -q`（job audit1208_pytest3，PYTHONUTF8=1，guard_run 900 s）**648 passed**
  （117.67 s，0 failed / 0 xfail）；`check_rules.py` 违规 0 / PENDING 0 / 警告 0；`verify_progress.py` FAILURES 0。
- **D-70（CLOSED，决策范围）**：`backtest/sanity.py` 的 S3 run 级冷启动起点取 `trading_days[0]`，而
  `backtest/run.py:501` 在 WF 传的是研究窗口（含样本内，20180116 起），引擎却只在 `trade_start`
  （首折样本外 20200102）起记录 `equity_daily`；漏斗还记录 `trade_start` 之前的 TRIGGERED（`funnel.json`
  首日 20160215）。后果：样本内信号被当成样本外首信号，40 个交易日的冷启动检查在生产接线下不再生效
  （只会退化地判 PASS）。
  - 复现：`tests/test_sanity.py::test_s3_run_start_uses_first_equity_day_not_research_window`
    （构造 2018 样本内信号 + 2020 样本外首信号 +45 日；修复前 S3=PASS 且 detail 为"距 trade_start 1 日"，
    修复后 FAIL）。运行记录 `logs/tmp/d70_red.txt`。
  - 修复：`evaluate_run` 的 `run_start` 改为实际样本外首日——`equity_daily` 的首个交易日（引擎的
    `_trading()` 门保证从 `trade_start` 起记录），无净值时回退 `days[0]`。
  - 影响：R-A 的唯一运行已因 D-69 作废（`void = D-69`，trials 仍计 3）；修复后用同一产物重算
    S3 仍为 PASS（+1 日，`logs/tmp/audit_check_s3b.txt`），不改变作废决定，也不影响任何已判定轮次。
  - 修复提交：`69de379`。
- **D-71（CLOSED，scripts/audit.py）**：X4 只加载 4 个基准品种，单手保证金全部低于 3 万元对应的安全线，
  `margin_band` 为空，检查退化成"30k 池 == 60k 池"（`runs/diag/audit-20261208-074439` 的 X4 data 可证）。
  - 修复：X4 改用全部候选品种（77 个）并要求夹层非空；`bool(band) or low == high` 的回退删除。
  - 证据：`scripts/audit.py --checks X4` → `runs/diag/audit-20261208-075531`：夹层 19 个品种，
    30k 池 ⊂ 60k 池（CF/OI/i/p/y 由 EXCLUDED 变 ACTIVE），入金日 E_ref 30000 → 30050 不跳升；X4 PASS。
  - 修复提交：`69de379`。
- 设计一致性：D-70 只让代码回到设计 §7.3 S3 的"距 trade_start"口径，不需要设计变更；D-71 只改审查脚本。
- 量化口径：D-70 属 P1/P24 的防护修复；X1~X10 在最终代码上全部 PASS（见
  `progress/audits/AUDIT_20261208.md`）。


## 2026-12-09 19:12 研究阶段会话：R-A 判定（failed）

- 开场检查：北京时间 19:12（**处于 K12 的 18:55–19:35 运维窗口内**，联网步骤推迟到窗口结束后再做；
  其中 19:22 误跑了一次 `net_preflight`（返回 `ok (kline)`，exit 0），此后再未在窗口内联网）。
  `check_environment.py` → ready（Python 3.11.9 / TqSdk 3.10.6，module_path 在 `future/.venv`）；
  凭据 TQ_AUTH_USER / TQ_AUTH_PASSWORD 可用（只判存在性，未打印）。
- git：HEAD `a0c7337`，工作区有上一会话遗留的 11 个未跟踪诊断目录（`runs/R-A/selected-diagnostic-20261208-*` ~
  `-20261209-*`）→ 原样提交 `d161a6a`（`future: 接收未提交改动（R-A selected 尺度诊断输出）`），未覆盖、未丢弃；
  `progress/approvals/` 无改动。
- 后台作业：`job.py status` 无 running（历史作业均结束）。
- 机械复核（HEAD `d161a6a` ≠ `last_green_commit` `71425bf`，按 0-总控 第二节第 7 条全量重跑）：

| 命令 | 结果 |
| --- | --- |
| `pytest tests -q`（job `checks_1209`，`PYTHONUTF8=1`，900 s） | **648 passed**（126.42 s，0 failed / 0 xfail） |
| `scripts/check_rules.py` | 违规 0 条，PENDING 0 条，警告 0 条 |
| `scripts/verify_progress.py` | V1~V23 全部 PASS，FAILURES 0 |

- 研究闸门：`audit.verdict = PASS`（`audit.head = 69de379`）；
  `git diff --name-only 69de379 HEAD -- future/cta future/backtest future/config … future/scripts/audit.py` 为空
  → 决策范围未变，闸门通过。
- 诊断补齐：`scripts/diag_summary.py --round R-A --run runs/R-A/auto-wf-20261208-190439
  --out progress/probe/R-A_diag_20261209.json`（job `r_a_diag_summary`，exit 0）→
  `checks = {cross_product_ok: false, cross_environment_ok: true, plateau_ok: true, extreme_pf_ok: false}`；
  参数平原最大下降 4.90%（`k_atr=+0.2`，基准 Calmar −0.1792）；跨品种 0/8（无品种达到 5 笔）；
  趋势年最大回撤 13.02%、震荡年 0.00%；11 个诊断运行的 `git_commit` 均为 `a0c7337`，
  与主运行 `71ac797` 之间在决策范围内无差异（`git diff --name-only 71ac797 a0c7337 -- cta backtest config scripts/audit.py` 为空）。
- R-A 判定：**failed**（`progress/rounds/R-A.md` §12）。硬门槛四项全部不达标——压力 PF 0.029 < 1.3、
  盈亏比 0.329 < 2.0、胜率 18.18% < 33%、笔数 11 < 100；参数平原 / 跨环境 / 蒙特卡洛通过但不足以抵消。
  失败原因不属于风险标尺可解释的情形，不设 R-A-V1。
- 无新缺陷；未作废任何判定（唯一作废运行仍是 D-69 的 `auto-wf-20261207-200839`）。


## 2026-12-10 研究阶段会话：R-B 正式 wf 接收 → Q4 排查发现 D-72 → DC-14 修复

- 开场检查：北京时间 07:12（不在 K12 的 18:55–19:35 运维窗口内）；`check_environment.py` → ready
  （Python 3.11.9 / TqSdk 3.10.6，module_path 在 `future/.venv`）；凭据可用（只判存在性，未打印）；
  ledger schema_version=2、migration.done=true；`progress/approvals/` 无改动。
- git：HEAD `8321ae5`，工作区只有上一会话遗留的未跟踪运行目录 `runs/R-B/auto-wf-20261209-192656/`
  → 原样提交 `f6ddda3`（`future: 接收未提交改动（r_b_wf_1209 作业输出）`），未覆盖、未丢弃。
- 后台作业：`r_b_wf_1209` status=done、exit 0（2026-12-09 19:26 启动）。
- 机械复核（HEAD `8321ae5` ≠ `last_green_commit` `d161a6a`，全量重跑；首次 `checks_1210` 因未带
  `PYTHONUTF8=1` 出现 40 个已知编码假失败，带 UTF-8 的 `checks_1210b` 全绿）：

| 命令 | 结果 |
| --- | --- |
| `pytest tests -q`（job `checks_1210b`，900 s） | **648 passed**（137.80 s，0 failed / 0 xfail；修复前基线） |
| `pytest tests -q`（job `checks_1210c`，修复后） | **650 passed**（115.57 s，0 failed / 0 xfail） |
| `scripts/check_rules.py` | 违规 0 条，PENDING 0 条，警告 0 条 |
| `scripts/verify_progress.py` | V1~V23 全部 PASS，FAILURES 0 |

- 研究闸门（R-B）：`audit.verdict = PASS`、`audit.head = 69de379`，`git diff --name-only 69de379 HEAD`
  在决策范围内为空 → 通过，随即接收 R-B 正式 wf 并记录（`074504f`，`trials_used` 33 → 36）。

### R-B 正式 wf 与 Q4 排查

- 运行 `runs/R-B/auto-wf-20261209-192656`（`--scale auto`）：`selected_scale = aggressive`，sanity **WARN**
  （S5 `IGNORE_OTHER_OWNER` 98%；S8 12 / 2436 = 0.00）；样本外 12 笔全部在 2020 年（**样本外回测，不代表未来收益**）。
- 漏斗：2020-08-07 权益 38226（回撤 7.09%）进入 CAUTION，同日策略 B 因连续 6 笔亏损被暂停；此后 1311 个交易日
  `paused = ["B"]`。恢复条件是「影子累计 ≥ +2R」，但影子账本 940 笔中 867 笔为 `SHADOW_STOP`、仅 16 笔为正、
  均值 **-1.009R**、暂停后 848 笔累计 R 从未 > 0（最大 0.0，最小 -957.37）。
- **D-72（CLOSED，提交 `f4bade0`）**：影子仓位只按初始止损平仓，不走 §4.6 的保本/吊灯/阶梯/时间止损，
  有利方向走到 1.5R 以上也不上移止损 → 任何使用追踪止损的策略在影子账本中必然≈-1R/笔，恢复条件结构性不可达
  （规则页 Q5、设计 §7.10 P2/P4；设计 §4.7 的原意是「按与真实成交相同」的规则开平仓）。复现方式：
  `runs/R-B/auto-wf-20261209-192656/folds/oos.json` 的 `stats.shadow_trades` 统计（`logs/tmp/rb_inspect3.py`）；
  同一运行 12 笔真实成交中 5 笔 `mfe_r ≥ 1.5`，按初始止损口径会从真实 +2.68R 变成 -11.7R（`logs/tmp/rb_real_vs_shadow.py`）。
- 修复：`cta/stops.py::StopManager.on_shadow_fill`（与 `on_fill` 同一 PositionState 构造）+ `backtest/shadow.py`
  持有独立 `StopManager`（`_manage_stop` 在未触发止损的每根 1H 结算时更新保本/吊灯/阶梯，时间止损与节前处理登记下一根开盘平仓）
  + `backtest/engine.py::_run_shadow` 传入 `atr_now`、`t_bars`、`next_trading_day`，`_shadow_rejections` 透传
  `risk_period`/`scale`/`ladder_step`。新增回归 `tests/test_shadow_ledger.py::test_shadow_stop_trails_to_breakeven_and_never_retreats`、
  `::test_shadow_time_stop_closes_at_next_open`。
- 设计变更 **DC-14**（`progress/decisions.md`）：影子仓位止损按 §4.6 与真实持仓同一状态机管理；
  `02-risk.md` §4.7 同步。不涉及规则页第四节不可变约束，§7.4/§7.5 门槛与试验预算不变。

### 影响与状态

- `runs/R-B/auto-wf-20261209-192656` 标 `void = "D-72"`（仍计 3 次试验），**不作判定**；R-B 保持 in_progress。
- R-A 的 HALT_NEW 与本缺陷同源（1414 个交易日未恢复），§12 判定依据受影响 → R-A 改回 `pending`，
  `runs/R-A/auto-wf-20261208-190439` 标 `void = "D-72"`（``trials_used`` 不变）。
- 研究闸门过期：`audit.head = 69de379`，决策范围自该提交起已有 D-72 的改动 → 登记 blocker `B-AUDIT-D72`
  （owner=user）；重新发 `00-排查-独立安全审查.txt` 取得 PASS 后才能重跑 R-A、R-B。
- 设计一致性：§4.6 状态机（保本 1.5R、吊灯 2.5×ATR、阶梯 k ≥ 2、T 恒为 1H 根数）、§4.7 状态迁移与恢复条件、
  §7.1 撮合顺序（下一根开盘 → 用该根 high/low 检查止损）均未改动门槛，只是把影子仓位接入同一止损状态机。
- TqSdk 口径：本次未改动任何 TqSdk 相关代码（无 `cta/broker/`、`cta/data/` 变更），K1~K16 不涉及。
- 量化口径（Q1）：P2/P4（状态机在回测中的恢复路径）、P19（盯市时点不变）、P30（无未来函数：止损更新在 K 线结算后作用于下一根）；
  Q5 由本修复满足；sanity 口径未改动。
- 数字核对：940 / 867 / 61 / 12 / -1.009R / 848 / -957.37 / 1311 均来自 `runs/R-B/auto-wf-20261209-192656/folds/oos.json`
  与 `sanity.json`；样本外 12 笔与 metrics.json 一致。


## 任务5 对照表（c2 验收用，2026-12-10 建立）

逐条对照 5-实盘工程与本地模拟 第二节验收与设计 §6.1/§6.2/§6.3/§6.6「启动参数」。
状态：✅ 已实现且有测试；⚠️ 实现存在但 app 层未接线；❌ 未实现（缺口）。

### §6.1 订单执行（Executor）

| 设计规则 | 实现 | 测试 | 状态 |
| --- | --- | --- | --- |
| 开仓对手价、5 秒超时、最多重报 3 次（+1 跳）、偏离放弃 | `cta/execution.py::Executor._limit_price/_reprice` | `test_execution.py::test_open_uses_opponent_price_and_tick_alignment`、`::test_open_abandoned_after_three_reprices`、`::test_entry_abandon_on_deviation` | ✅ |
| 策略平仓不放弃、止损 +2 跳/3 秒 | `Executor._timeout/_limit_price` | `::test_stop_order_uses_extra_ticks_and_is_never_abandoned` | ✅ |
| 封板保持排队不撤单、对手盘恢复后重报 | `locked_against` + `Executor._hold_at_limit/_reprice` | `::test_stop_not_cancelled_while_limit_locked_then_reprices` | ✅ |
| 成交判定 = `volume_left==0` + `trade_records` | `Executor.on_update/_collect` | `::test_fill_detected_by_zero_volume_left_and_trade_records`、`::test_finished_with_volume_left_is_not_filled` | ✅ |
| 超时不代表已撤单 | `Executor._cancel` | `::test_timeout_is_not_cancel_confirmation` | ✅ |
| SHFE/INE 平今/平昨 offset | `choose_offset` | `::test_choose_offset_shfe_today_and_other_exchanges`、`::test_close_offset_follows_exchange_and_position_age` | ✅ |
| 幂等：确定性 `order_id`、重启接管不重报 | `deterministic_order_id` + `Executor._adopt` | `::test_deterministic_order_id_is_stable`、`::test_idempotent_submit_and_adopt_after_restart` | ✅ |
| 断言：禁 `KQ.`、开仓 `volume==1`（broker 层） | `Executor._validate`、`cta/broker/tq.py::TqBroker.send_order` | `::test_assert_rejects_kq_symbol_and_bad_direction`、`test_tq_broker.py::test_send_order_rejects_main_contract_and_volume` | ✅ |
| ORDER_RATE 只计开仓报撤单 | `Executor._send/_cancel` + `cta/guard.py` | `::test_order_rate_counts_only_open_orders` | ✅ |
| `--dry-run` 只记录不报单 | `Executor.dry_run` | `::test_dry_run_does_not_insert` | ✅ |
| 报价按 `price_tick` 取整并夹在涨跌停 | `round_to_tick`/`clamp_price` | `::test_round_to_tick_and_clamp` | ✅ |
| 集合竞价不报单、开盘 60 秒后开仓（实盘时序） | 回测侧 `SimBroker` 已实现 | `test_sim_broker.py::test_session_open_extra_slip`、`::test_session_end_signal_fills_next_session`；**app 主循环侧未接线** | ⚠️ |
| 换月边界 gap 换算（`ref_new = ref_old + gap`） | `cta/data/roll.py::shift_price_across_roll` | `test_sim_broker.py::test_shift_price_across_roll`；**app 侧调用未接线** | ⚠️ |
| 每笔成交记录 ref−fill 滑点（分类） | 回测侧已记录 | **app 侧未实现** | ❌ |

### §6.2 主力自动换月

| 设计规则 | 实现 | 测试 | 状态 |
| --- | --- | --- | --- |
| 日终 15:15 判定 + 双确认 + OI 比值 | `roll_plan`（`cta/data/roll.py`） | `test_roll.py::test_roll_plan_requires_two_confirm_days`、`::test_roll_plan_none_when_main_unchanged` | ✅ |
| 强制期限与远月选择 | `roll_plan` | `::test_roll_plan_forced`、`::test_roll_plan_forced_uses_far_contract` | ✅ |
| 两腿执行、止损迁移、风控复核、ROLL_ABORT | `cta/execution.py::RollExecutor` | `test_execution.py::test_roll_two_legs_and_stop_migration`、`::test_roll_risk_check_failure_only_closes`、`::test_roll_new_leg_abandoned_aborts` | ✅ |
| 换月后订阅新合约 | `TqBroker.subscribe_contract` | `test_tq_broker.py::test_subscribe_day_adds_current_contracts` | ✅ |
| 次日首根结算后执行换月（调度接线） | — | 仅 roll_plan/RollExecutor 单测，**app 调度未接线** | ⚠️ |

### §6.3 本地状态持久化与恢复

| 设计规则 | 实现 | 测试 | 状态 |
| --- | --- | --- | --- |
| `state.json` 原子写 + 10 份滚动备份 | `StateStore.save/rotate/atomic_write_json` | `test_state.py::test_save_is_atomic_and_leaves_no_tmp_file`、`::test_rotation_keeps_ten_backups_and_drops_oldest` | ✅ |
| 主文件损坏回退最近备份 | `StateStore.load` | `::test_corrupt_primary_falls_back_to_newest_backup`、`::test_corrupt_backup_is_skipped`、`::test_all_copies_corrupt_raises` | ✅ |
| `journal.sqlite` 8 张表与字段 | `Journal` | `::test_journal_creates_all_design_tables`、`::test_journal_columns_match_design`、`::test_journal_append_signal_and_order_lifecycle` | ✅ |
| `control.json`（pause/resume/flatten/status） | `cta/control.py` + `scripts/ctl.py` | `test_control.py` 12 项 | ✅ |
| 启动恢复 1：读取 state.json 并回退 | `StateStore.load` | 同上 | ✅ |
| 启动恢复 2–5：等账户就绪、撤遗留委托、四种对账、离线回放、DOWNTIME、`POSITION_MISMATCH` 保持 | 仅 `write_downtime` 辅助 | `::test_event_detail_is_json_and_downtime_written`；**对账与回放未实现** | ❌ |

### §6.6 启动参数（app 层）

| 设计规则 | 实现 | 测试 | 状态 |
| --- | --- | --- | --- |
| `--mode <paper\|shadow\|live> --frozen <目录> [--dry-run] [--minutes N]`；缺 `--frozen` 或 SHA256SUMS 失败拒绝启动、非 0 退出 | `cta/app.py` 目前只有模块 docstring | 无 | ❌ |
| 运行时配置 = `load_runtime(冻结目录, config/)`，overlay 只能收紧 | `cta/config.py::load_runtime`、`_apply_overlay` | `test_config.py`（含 overlay 放宽拒绝、SHA256SUMS 用例） | ✅（配置层）／⚠️（app 未接线） |
| `CANDIDATE.json` 的 `conditional=true` → 强制保守尺度 + `conditional_max_products` | 配置项 `settings.position.conditional_max_products` 已校验 | 无 app 层用例 | ❌ |
| `paper` 不做计划重启；19:00–19:30 运维窗口内不重启、不同步、不新建连接 | `settings.runtime.restart_times/maintenance_window` 已定义 | 无调度用例 | ❌ |
| 心跳 `state/heartbeat`（30 秒）、`state/app.pid` | `scripts/healthcheck.py`、`scripts/supervise.py` 已实现并测试 | `test_deploy.py::test_healthcheck_*` 4 项、`::test_supervise_*` 4 项 | ✅（脚本层）／❌（app 写入侧） |

### 结论与剩余工作

- **已覆盖**：§6.1 订单状态机全部规则、§6.2 换月规则与两腿执行、§6.3 存储/备份/流水/控制文件、§6.6 配置加载与冻结校验（配置层）。
- **缺口全部集中在 app 层**：`cta/app.py` 仍是空壳（192 字节 docstring），因此 §6.5 调度表、§6.6 启动参数、§6.3 启动恢复 2–5（对账/离线回放）、实盘侧集合竞价与滑点归因、换月调度接线均未实现。
- 对应测试文件尚不存在：`tests/test_app_args.py`（c2 启动参数）、`tests/test_app_clock.py`（c5 结算时序）、`tests/test_roll_live.py`、`tests/test_replay_parity.py`（c4）。
- **c2/c4/c5 保持 pending**；下一步按 cta/app.py → test_app_args → test_app_clock → test_replay_parity/test_roll_live 的顺序补齐，每步提交并复核。



## 2026-12-10 独立审查（00）：D-73 影子账本 1R 金额口径

- **D-73（CLOSED，提交 `54acfa7`；决策范围 `backtest/shadow.py`）**：影子仓位的 `r_money` 仍按 `stop_dist × multiplier`
  计算（`backtest/shadow.py:on_open`），而真实持仓按设计 §4.6「1R 金额」
  `(R + slip_stop_ticks × price_tick) × multiplier + roundtrip_fee` 计算（`cta/stops.py:r_money`，
  由 `on_fill` 写入）。同一成交价与止损距离下，影子 R 倍数的分母比真实持仓小（示例：200 vs 232.004），
  `HALT_NEW` 的「影子累计 > 0R」与策略暂停的「影子累计 ≥ +2R」因此与真实成交不同口径，
  违反设计 §4.6/§4.7（影子账本与真实成交同一规则）与 DC-14 的意图。
- 复现：`tests/test_shadow_ledger.py::test_shadow_r_money_uses_design_1r_formula`
  （修复前 `pnl/r_multiple = 200.0`，期望 232.004）。
- 修复：`backtest/shadow.py:on_open` 用 `state.r_money`（`StopManager.on_shadow_fill` 按 §4.6 写入）。
- 影响：R-A、R-B 的运行已因 D-72 作废且轮次为 pending，本缺陷不新增作废；修复触及决策范围，
  研究闸门需在本轮审查取得 PASS 后恢复。
- 验证：`tests/test_shadow_ledger.py` 7 passed；全量 `pytest tests -q` 652 passed；
  `scripts/check_rules.py` 0/0/0；`scripts/verify_progress.py` FAILURES 0；最终 `audit.py --all`
  `runs/diag/audit-20261211-002545` X1~X10 全 PASS。**CLOSED（`54acfa7`）**。




## 2026-12-10 独立审查（00）：D-74 X3 未检查 E 排名

- **D-74（CLOSED，提交 `54acfa7`；决策范围 `scripts/audit.py`）**：00-排查 X3 要求「截断到 d，重算 d 及之前的 Regime、交易池、
  E_ref、ry、**E 排名**」；`scripts/audit.py:check_x3/_compare_prefix` 只比较 `_regime`、`_term_effective`（ry）、
  `universe_history` 与 `equity_daily`（净值/E_ref 可由净值前缀推出），**未比较策略 E 的周排名**
  （`XSMomStrategy._long_rank/_short_rank/_momentum`）。E 排名是 §5.7、§7.1 的日终输入（规则页 Q6、P26），
  该缺口使 X3 无法发现 E 排名使用未来数据的回归。
- 复现：`tests/test_audit.py::test_audit_x3_rank_prefix_detects_changed_e_ranking`（修复前 ImportError：
  `_rank_prefix_mismatch` 不存在）。
- 修复：`scripts/audit.py` 增加 E 排名记录与截断前缀比较；X3 在同一组 5 个截断日上对 E 排名逐周比较。
- 影响：不改变任何已判定的运行（R-A/R-B 已作废、轮次 pending）；修复触及决策范围，研究闸门需本轮 PASS。
- 验证：`tests/test_audit.py` 4 passed；`audit.py --checks X3` → `runs/diag/audit-20261210-235914`
  （17 品种、206 周、5 个截断日，PASS）；最终 `audit.py --all` → `runs/diag/audit-20261211-002545`
  （X3 PASS，`e_rank_bad = []`）。**CLOSED（`54acfa7`）**。


## 2026-12-11 研究阶段会话：R-A 重跑接收 → Q4 发现 D-75 → 修复

- 开场检查：北京时间 07:09（不在 K12 的 18:55–19:35 运维窗口内）；`check_environment.py` → ready
  （Python 3.11.9 / TqSdk 3.10.6，module_path 在 `future/.venv`）；凭据可用（只判存在性，未打印）；
  ledger schema_version=2、migration.done=true；`progress/approvals/` 无改动。
- git：HEAD `468d9e2`，工作区只有上一会话作业输出 `runs/R-A/auto-wf-20261211-010046/` → 原样提交
  `1b53795`（`future: 接收未提交改动`），未覆盖、未丢弃。`git pull --rebase origin develop` 失败
  （GitHub `Empty reply from server`），按规则页第五节第 1 条记录后本会话不再 pull。
- 后台作业：`r_a_wf_1211` status=done、exit 0（01:00:45 启动、04:56 完成）；无其它 running。
- 机械复核（HEAD ≠ `last_green_commit`，全量重跑；首次未带 `PYTHONUTF8=1` 出现 40 个已知编码假失败，
  带 UTF-8 后全绿）：

| 命令 | 结果 |
| --- | --- |
| `pytest tests -q`（`guard_run` 900 s，UTF-8） | **652 passed**（112.95 s，0 failed / 0 xfail；修复前基线） |
| `pytest tests -q`（D-75 修复后） | **653 passed**（114.58 s，0 failed / 0 xfail） |
| `scripts/check_rules.py` | 违规 0 条，PENDING 0 条，警告 0 条 |
| `scripts/verify_progress.py` | V1~V23 全部 PASS，FAILURES 0 |

### R-A 重跑接收与 Q4 漏斗排查

- 运行 `runs/R-A/auto-wf-20261211-010046`（`--scale auto`）：`selected_scale = normal`，sanity **WARN**
  （S1~S7 PASS；S8 66 / 2724 = 0.02）。样本外指标（base 成本，**样本外回测，不代表未来收益**）：
  CAGR −3.38%、最大回撤 18.28%、Calmar −0.185、Sharpe −0.581、PF 0.586、胜率 40.9%、
  盈亏比 0.847、笔数 66、`exp_r` −0.237。
- 漏斗（`equity.csv` / `funnel.json`）：2020-03-09 回撤 8.76% 进入 CAUTION；2020-06-17 回撤 13.33%
  进入 HALT_NEW，2020-06-24 恢复 CAUTION（影子账本 > 0R）；2023-09-13 回撤 18.28% 进入 **FLATTEN** 后
  直到样本外结束（557 个交易日）再无成交。TRIGGERED 合计 12,705（2018–2025 每年 46–3181），
  实际成交 66 笔——差距来自账户风控状态与 FLATTEN，不是数据或信号缺失。
- **D-75（OPEN → CLOSED，提交 `9e3e1b6`；决策范围 `backtest/engine.py`）**：`BacktestEngine._mark`
  在 FLATTEN 时只登记平仓，从不调用 `guard.on_flat_done()`；而 `LOCKED` 只在 `on_flat_done()`
  中产生，`on_new_day()` 的 `bt_lock_days` 模拟复位也只对 LOCKED 生效。因此回测一旦进入 FLATTEN
  （回撤 ≥ 18%，或人工清仓后无持仓）便永久停止开仓，违反设计 §4.7「回测中的恢复路径…缺一不可，
  否则回测会在一次回撤后永久停止开仓」与规则页 Q5，使 2023-09-13 之后的 557 个交易日被人为截断。
- 复现：`tests/test_engine.py::test_flatten_reaches_locked_and_sim_reset_allows_new_entries`
  （修复前 `flatten_events == []`、0 笔交易；修复后记录 SIM_RESET 并恢复 1 笔交易）。
- 修复：`_mark` 在 FLATTEN 且无 OPEN_PHASES 持仓、无挂单时调用 `self.guard.on_flat_done()`；
  之后由既有 `on_new_day()` 在 `bt_lock_days`（20）后模拟复位，事件写入 `meta.flatten_events`。
- 影响：该缺陷影响 R-A 重跑结果（S8 与 2023 年后零交易），`runs/R-A/auto-wf-20261211-010046`
  标 `void = "D-75"`（仍计 3 次试验，`trials_used` = 39），R-A 改回 `pending`；修复后需重新发
  `00-排查-独立安全审查.txt` 取得 PASS 才能重跑。该修复同时消除其余轮回测在深度回撤后的同类截断风险。
- 设计一致性：修复完全按设计 §4.7 状态表（FLATTEN 平仓完成 → LOCKED；LOCKED 持续 `bt_lock_days`
  后模拟人工复位），不需要设计变更；未触及规则页第四节不可变约束，§7.4/§7.5 门槛不变。
- TqSdk 口径：本次未改动 TqSdk 相关代码（无 `cta/broker/`、`cta/data/` 变更），K1~K16 不涉及。
- 量化口径（Q1）：P3（状态机恢复路径）、P19（盯市时点不变）、P24（sanity 生成不变）；Q3 该运行
  sanity 非 FAIL（WARN），Q5 由本修复满足；数字 66 / 2724 / 12,705 / 557 / 18.28% 均来自
  `runs/R-A/auto-wf-20261211-010046/` 的 `sanity.json`、`funnel.json`、`equity.csv`、`metrics.json`。
- 研究闸门：`audit.head = 54acfa7` 的 PASS 因 D-75 改动决策范围而过期；登记 blocker
  `B-AUDIT-D75`（owner=user），下一次必须发 `00`。


## 2026-12-11 独立审查（00）：D-76 尺度强制、D-77 交易池滞回

- **D-76（CLOSED，提交 `dfff123`；决策范围 `backtest/engine.py`、`tests/test_engine.py`）**：
  设计 §5.14 要求「`AccountGuard` 处于 `CAUTION`、或 `candidate.conditional = true` 时，所有策略强制使用保守尺度」，
  §4.7 要求「单策略连续 4 笔亏损降为保守尺度」。实现里 `_apply_scale_plan` 只把逐折选中尺度写进策略参数，
  `CAUTION` 与连亏降档只出现在 `_scale_for`（`scale_usage_time` 报告）与 `portfolio.resolve_scale`（`scale_usage` 报告），
  **真实信号仍按逐折尺度计算**（复现输出：`['aggressive', 'aggressive', ...]`）。后果：
  (a) §5.14 的强制收紧在回测中完全未生效，`CAUTION` 期间按正常/激进参数开仓，风险高于设计；
  (b) `scale_usage` / `scale_usage_time` 报告与真实参数不一致（P5 的防护正是这份报告）。
- 复现：`tests/test_engine.py::test_caution_forces_conservative_scale_in_backtest`、
  `test_demoted_strategy_uses_conservative_scale_in_backtest`（修复前均 `AssertionError: {'aggressive'} != {'conservative'}`）。
- 修复：新增 `BacktestEngine._sync_scales()`，把「逐折尺度」与 `guard.strategy_scale()`（CAUTION / 降档 → conservative）
  取更保守者后 `set_scale`；`_apply_scale_plan` 记录逐折基准尺度并调用它，`_step` 在每根 1H 结算前再同步一次
  （只影响新信号、不重置策略状态）；`_scale_for` 改为返回策略真实尺度，报告与实现一致。
- 影响：改变 `CAUTION`/降档期间的开仓参数与成交集合。当前未作废 run 为 0（R-A 3 次均 `void`、R-B 1 次 `void`），
  无 passed/conditional/failed/exhausted 轮次受影响，`trials_used` 仍 39；修复触及决策范围，研究闸门需本审查 PASS。
- 验证：新增 2 个用例通过；全量 `pytest tests -q` **655 passed**；`check_rules` 违规 0 / PENDING 0 / 警告 0；
  `verify_progress` V1~V23 PASS、FAILURES 0。

- **D-77（CLOSED，提交 `818693e`；决策范围 `backtest/engine.py`、`tests/test_engine.py`）**：
  设计 §4.2 规则 2 与 §4.4 规定「已在池（前一日 ACTIVE 或 WATCH）：`margin_est > 1.15 × L` 连续 `pool_exit_days` 日才出池」，
  滞回的作用是让交易池与 E 的排名样本保持连续。`cta/universe.py:evaluate_snapshot` 支持
  `prev_status` / `prev_exit_days`，`UniverseFilter.evaluate` 也传了；但 `BacktestEngine._update_universe`
  调用时**两个参数都没传**，回测里 `in_pool` 恒为假、`pool_exit_days` 形同虚设，保证金一超过 `L` 就立刻出池。
- 复现：`tests/test_engine.py::test_universe_hysteresis_keeps_product_for_two_days`（用可控保证金斜坡，
  修复前第 1 天进入滞回带即 `EXCLUDED`，修复后滞回带留池、超 1.15L 连续 2 日才出池）。
- 修复：`_update_universe` 传入 `prev_status=self.universe_status.get(product)` 与前一日决策的 `exit_days`。
- 影响：回测交易池比设计更严格（品种提前出池），影响 ACTIVE 品种数、E 的 `min_active` 排名样本与后续开仓；
  当前无未作废运行，故不新增作废，`trials_used` 不变。
- 验证：`pytest tests -q` **656 passed**；`scripts/check_rules.py` 违规 0 / PENDING 0 / 警告 0；
  `scripts/verify_progress.py` V1~V23 全部 PASS、FAILURES 0。

- 设计一致性：两处修复都按现有设计条文实现，未放宽 §7.4/§7.5，未触及规则页第四节不可变约束，无需设计变更（DC）。
- TqSdk 口径：两次修复都不涉及 TqSdk 调用（未改 `cta/broker/`、`cta/data/`、脚本取数），K1~K16 不受影响。
