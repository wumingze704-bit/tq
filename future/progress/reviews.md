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

