"""配置加载、结构校验与不可变约束（设计 §2.5、§7.2、§1.6；规则页第四节 C2–C7）。"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from cta import config as cfgmod
from cta.config import ConfigError, load_config, load_research, load_runtime, validate_constraints

ROOT = Path(__file__).resolve().parents[1]
FILES = ("settings.toml", "universe.toml", "strategies.toml", "costs.toml")


def original(name: str) -> str:
    return (ROOT / "config" / name).read_text(encoding="utf-8")


def _find(lines: list[str], section: str, key: str) -> tuple[int, bool]:
    """返回 (行号, 是否在目标节内)；找不到返回 (-1, False)。"""
    header = f"[{section.strip('[]')}]"
    inside = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            inside = stripped == header
            continue
        if inside and "=" in stripped and stripped.split("=", 1)[0].strip() == key:
            return index, True
    return -1, False


def set_key(text: str, section: str, key: str, value: str) -> str:
    """把 `[section]` 中 `key = ...` 替换为 `key = value`（section 可带方括号）。"""
    lines = text.splitlines()
    index, found = _find(lines, section, key)
    assert found, f"未找到 [{section.strip('[]')}].{key}"
    lines[index] = f"{key} = {value}"
    return "\n".join(lines) + "\n"


def drop_key(text: str, section: str, key: str) -> str:
    lines = text.splitlines()
    index, found = _find(lines, section, key)
    assert found, f"未找到 [{section.strip('[]')}].{key}"
    del lines[index]
    return "\n".join(lines) + "\n"


def add_key(text: str, section: str, line: str) -> str:
    header = f"[{section.strip('[]')}]"
    lines = text.splitlines()
    for index, item in enumerate(lines):
        if item.strip() == header:
            lines.insert(index + 1, line)
            return "\n".join(lines) + "\n"
    raise AssertionError(f"未找到 [{section.strip('[]')}]")


def add_section(text: str, section: str, body: str) -> str:
    return text.rstrip("\n") + f"\n\n[{section.strip('[]')}]\n{body}\n"


def build_config(tmp_path: Path, **mutators: object) -> Path:
    """按需改写四份 TOML，写入临时 config/ 目录。"""
    target = tmp_path / "config"
    target.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        text = original(name)
        mutator = mutators.get(name.replace(".toml", ""))
        if callable(mutator):
            text = mutator(text)
        (target / name).write_text(text, encoding="utf-8")
    return target


# ---------------------------------------------------------------------------
# 合法配置与目录结构
# ---------------------------------------------------------------------------


def test_valid_config_loads() -> None:
    """设计 §2.5：四份配置加载成功，八个策略齐全、运行模式不写入配置。"""
    cfg = load_research(ROOT / "config")
    assert not hasattr(cfg.settings.runtime, "mode")
    assert cfg.universe.pool.mode == "dynamic"
    assert set(cfg.universe.pool.permitted_exchanges) <= set(cfgmod.PERMITTED_EXCHANGES)
    assert len(cfg.universe.products) >= 17
    assert set(cfg.strategies.strategies) == set(cfgmod.STRATEGY_NAMES)
    assert cfg.strategies.strategies["E"].enabled is True
    assert cfg.strategies.strategies["E"].risk_period == "h4"
    assert cfg.costs.products == {}          # 品种覆盖节可选，默认全部按 [broker] 规则
    assert cfg.universe.candidate_products() == tuple(cfg.universe.products)
    assert cfg.settings.portfolio.priority_base == 9


def test_benchmark_is_subset_of_products() -> None:
    cfg = load_research(ROOT / "config")
    assert set(cfg.universe.pool.benchmark) <= set(cfg.universe.products)
    assert len(cfg.universe.pool.benchmark) == 10


def test_all_discovered_products_present() -> None:
    """任务 1 c9：`universe.toml` 含品种发现输出中的全部品种（设计 §3.10 第 3 条）。"""
    payload = json.loads(
        (ROOT / "progress" / "probe" / "products_20261203.json").read_text(encoding="utf-8"))
    discovered = payload["products"]
    expected = {name for name, item in discovered.items() if not item.get("excluded")}
    cfg = load_research(ROOT / "config")
    assert set(cfg.universe.products) == expected
    for name in expected:
        item = cfg.universe.products[name]
        assert item.exchange == discovered[name]["exchange"], name
        assert item.sector, name                     # 表外品种也必须已归类（§4.1）
        assert item.cluster, name
        assert item.limit_pct == discovered[name]["limit_pct"], name


def test_frozen_files_cover_design_list() -> None:
    assert "config/settings.toml" in cfgmod.FROZEN_FILES
    assert "CANDIDATE.json" in cfgmod.FROZEN_FILES
    assert "cta/data/roll.py" in cfgmod.FROZEN_FILES
    assert "cta/strategies/k_keltner_fade.py" in cfgmod.FROZEN_FILES
    assert "cta/fuse.py" in cfgmod.FROZEN_FILES
    assert all("*" not in name for name in cfgmod.FROZEN_FILES)


def test_limit_pct_values_are_nan_or_ratio() -> None:
    cfg = load_research(ROOT / "config")
    for product in cfg.universe.products.values():
        assert math.isnan(product.limit_pct) or 0 < product.limit_pct < 1


def test_validate_constraints_accepts_current_config() -> None:
    validate_constraints(load_research(ROOT / "config"))


# ---------------------------------------------------------------------------
# 不可变约束（规则页第四节）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("file", "section", "key", "value", "constraint"),
    [
        ("settings", "position", "lots_per_product", "2", "C2"),
        ("settings", "position", "caution_max_products", "5", "C3"),
        ("settings", "position", "conditional_max_products", "5", "C3"),
        ("settings", "position", "max_products_cap", "5", "C3"),
        ("settings", "risk", "margin_target_pct", "0.5", "C3"),
        ("settings", "risk", "margin_hard_pct", "0.6", "C3"),
        ("settings", "risk", "per_lot_margin_pct", "0.2", "C4"),
        ("settings", "risk", "per_trade_pct", "0.03", "C4"),
        ("settings", "risk", "caution_r_pct", "0.05", "C4"),
        ("settings", "risk", "pool_feasible_ratio", "1.2", "C4"),
        ("settings", "stops", "initial_atr_mult", "2.5", "C5"),
        ("settings", "stops", "min_initial_atr_mult", "0.5", "C5"),
        ("settings", "stops", "breakeven_r", "1.6", "C5"),
        ("settings", "stops", "chandelier_atr_mult", "3.0", "C5"),
        ("settings", "guard", "caution_dd", "0.08", "C6"),
        ("settings", "guard", "halt_dd", "0.13", "C6"),
        ("settings", "guard", "flatten_dd", "0.19", "C6"),
        ("settings", "guard", "recover_dd", "0.08", "C6"),
        ("settings", "risk", "heat_pct", "0.09", "heat_pct"),
        ("settings", "risk", "caution_heat_pct", "0.09", "caution_heat_pct"),
        ("universe", "pool", "permitted_exchanges", '["SHFE", "INE"]', "C3a"),
        ("universe", "pool", "mode", '"static"', "dynamic"),
    ],
)
def test_settings_constraints_rejected(
    tmp_path: Path, file: str, section: str, key: str, value: str, constraint: str
) -> None:
    """规则页第四节：每条不可变约束越界都必须拒绝加载，错误信息含约束编号。"""
    mutator = lambda t: set_key(t, f"[{section}]", key, value)  # noqa: E731
    directory = build_config(tmp_path, **{file: mutator})
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert constraint in str(excinfo.value)


def test_tier_bound_rejected(tmp_path: Path) -> None:
    directory = build_config(
        tmp_path, settings=lambda t: set_key(t, "[position]", "max_products_tiers", "[[0, 3], [36000, 5]]")
    )
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "C3" in str(excinfo.value)


def test_c7_period_rejected(tmp_path: Path) -> None:
    directory = build_config(
        tmp_path, strategies=lambda t: set_key(t, "[A.params.normal]", "period", '"30m"')
    )
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "C7" in str(excinfo.value)


def test_c5_risk_period_rejected(tmp_path: Path) -> None:
    directory = build_config(tmp_path, strategies=lambda t: set_key(t, "[G]", "risk_period", '"1d"'))
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "C5" in str(excinfo.value)


def test_strategy_products_key_rejected(tmp_path: Path) -> None:
    """C3a：策略不得设置品种白名单，出现 products 键即报未知键。"""
    directory = build_config(
        tmp_path, strategies=lambda t: add_key(t, "[A]", 'products = ["FG", "SA"]')
    )
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "未知键" in str(excinfo.value)


def test_unknown_key_rejected(tmp_path: Path) -> None:
    directory = build_config(tmp_path, settings=lambda t: add_key(t, "[risk]", "bogus_key = 1"))
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "未知键" in str(excinfo.value)


def test_missing_key_rejected(tmp_path: Path) -> None:
    directory = build_config(tmp_path, settings=lambda t: drop_key(t, "[risk]", "per_trade_pct"))
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "缺失键" in str(excinfo.value)


def test_type_error_rejected(tmp_path: Path) -> None:
    directory = build_config(tmp_path, settings=lambda t: set_key(t, "[risk]", "per_trade_pct", '"600"'))
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "类型错误" in str(excinfo.value)


def test_nan_not_allowed_outside_allowed_fields(tmp_path: Path) -> None:
    directory = build_config(tmp_path, settings=lambda t: set_key(t, "[risk]", "pool_feasible_ratio", "nan"))
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "nan" in str(excinfo.value)


def test_broker_nan_rejected(tmp_path: Path) -> None:
    """设计 §7.2：[broker] 不允许 nan。"""
    directory = build_config(tmp_path, costs=lambda t: set_key(t, "[broker]", "fee_ratio", "nan"))
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "nan" in str(excinfo.value)


@pytest.mark.parametrize(
    ("key", "value"),
    [("fee_ratio", "0.0002"), ("close_today_mult", "2.0"), ("margin_add", "0.02")],
)
def test_broker_values_must_match_design(tmp_path: Path, key: str, value: str) -> None:
    """规则页 Q8：AI 不得修改 [broker] 的数值（V21 同口径）。"""
    directory = build_config(tmp_path, costs=lambda t: set_key(t, "[broker]", key, value))
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "Q8" in str(excinfo.value)


def test_unknown_product_rejected(tmp_path: Path) -> None:
    directory = build_config(tmp_path, universe=lambda t: add_key(t, "[products.FG]", "extra = 1"))
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "未知键" in str(excinfo.value)


def test_product_exchange_must_be_permitted(tmp_path: Path) -> None:
    directory = build_config(
        tmp_path, universe=lambda t: set_key(t, "[products.FG]", "exchange", '"INE"')
    )
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "C3a" in str(excinfo.value)


def test_benchmark_must_exist_in_products(tmp_path: Path) -> None:
    directory = build_config(
        tmp_path, universe=lambda t: set_key(t, "[pool]", "benchmark", '["c", "extra"]')
    )
    with pytest.raises(ConfigError):
        load_research(directory)


def test_costs_override_unknown_product_rejected(tmp_path: Path) -> None:
    body = "open_fee = nan\nclose_fee = nan\nclose_today_fee = nan\nbroker_margin_rate = nan"
    directory = build_config(tmp_path, costs=lambda t: add_section(t, "products.XX", body))
    with pytest.raises(ConfigError):
        load_research(directory)


# ---------------------------------------------------------------------------
# 冻结目录与 overlay（设计 §1.6）
# ---------------------------------------------------------------------------


def make_frozen(tmp_path: Path) -> Path:
    import hashlib

    frozen = tmp_path / "frozen"
    (frozen / "config").mkdir(parents=True, exist_ok=True)
    for name in FILES:
        (frozen / "config" / name).write_text(original(name), encoding="utf-8")
    (frozen / "CANDIDATE.json").write_text('{"id": "T1", "conditional": false}', encoding="utf-8")
    lines = []
    for name in cfgmod.FROZEN_FILES:
        target = frozen / name
        if name.startswith("cta/"):
            target.parent.mkdir(parents=True, exist_ok=True)
            source = ROOT / name
            if source.is_file():
                target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
            else:
                # 任务 4 才实现的策略模块：测试用占位文件，保证清单可校验。
                target.write_text('"""尚未实现（任务 4）"""\n', encoding="utf-8")
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        lines.append(f"{digest}  {name}")
    (frozen / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return frozen


def test_load_runtime_ok(tmp_path: Path) -> None:
    frozen = make_frozen(tmp_path)
    cfg = load_runtime(frozen, None)
    assert cfg.frozen_dir.endswith("frozen")
    assert cfg.overlays == ()


def test_sha_mismatch_rejected(tmp_path: Path) -> None:
    frozen = make_frozen(tmp_path)
    (frozen / "config" / "settings.toml").write_text(original("settings.toml") + "\n", encoding="utf-8")
    with pytest.raises(ConfigError) as excinfo:
        load_runtime(frozen, None)
    assert "SHA256" in str(excinfo.value)


def test_missing_frozen_file_rejected(tmp_path: Path) -> None:
    frozen = make_frozen(tmp_path)
    (frozen / "config" / "costs.toml").unlink()
    with pytest.raises(ConfigError) as excinfo:
        load_runtime(frozen, None)
    assert "缺失" in str(excinfo.value)


def test_overlay_tighten_ok(tmp_path: Path) -> None:
    frozen = make_frozen(tmp_path)
    overlay_dir = tmp_path / "overlay"
    overlay_dir.mkdir()
    (overlay_dir / "overlay_a.toml").write_text(
        "[settings.position]\nmax_products_cap = 2\n\n[strategies.A]\nallow_open = false\n"
        'max_scale = "conservative"\n\n[universe.pool]\ndisable_products = ["SA"]\n',
        encoding="utf-8",
    )
    cfg = load_runtime(frozen, overlay_dir)
    assert cfg.settings.position.max_products_cap == 2
    assert cfg.strategies.strategies["A"].allow_open is False
    assert cfg.strategies.strategies["A"].max_scale == "conservative"
    assert cfg.strategies.strategies["A"].effective_scale == "conservative"
    assert "SA" in cfg.universe.pool.disable_products
    assert "SA" not in cfg.universe.candidate_products()
    assert len(cfg.overlays) == 1


def test_overlay_loosen_rejected(tmp_path: Path) -> None:
    frozen = make_frozen(tmp_path)
    overlay_dir = tmp_path / "overlay"
    overlay_dir.mkdir()
    (overlay_dir / "overlay_a.toml").write_text("[settings.position]\nmax_products_cap = 2\n", encoding="utf-8")
    (overlay_dir / "overlay_b.toml").write_text("[settings.position]\nmax_products_cap = 3\n", encoding="utf-8")
    with pytest.raises(ConfigError) as excinfo:
        load_runtime(frozen, overlay_dir)
    assert "只能收紧" in str(excinfo.value)


def test_overlay_scale_loosen_rejected(tmp_path: Path) -> None:
    frozen = make_frozen(tmp_path)
    overlay_dir = tmp_path / "overlay"
    overlay_dir.mkdir()
    (overlay_dir / "overlay_a.toml").write_text('[strategies.B]\nmax_scale = "conservative"\n', encoding="utf-8")
    (overlay_dir / "overlay_b.toml").write_text('[strategies.B]\nmax_scale = "normal"\n', encoding="utf-8")
    with pytest.raises(ConfigError) as excinfo:
        load_runtime(frozen, overlay_dir)
    assert "保守" in str(excinfo.value)


def test_overlay_non_whitelist_rejected(tmp_path: Path) -> None:
    frozen = make_frozen(tmp_path)
    overlay_dir = tmp_path / "overlay"
    overlay_dir.mkdir()
    (overlay_dir / "overlay_a.toml").write_text("[risk]\nper_trade_pct = 0.01\n", encoding="utf-8")
    with pytest.raises(ConfigError) as excinfo:
        load_runtime(frozen, overlay_dir)
    assert "不允许的段" in str(excinfo.value)


def test_overlay_allow_open_only_false(tmp_path: Path) -> None:
    frozen = make_frozen(tmp_path)
    overlay_dir = tmp_path / "overlay"
    overlay_dir.mkdir()
    (overlay_dir / "overlay_a.toml").write_text("[strategies.B]\nallow_open = true\n", encoding="utf-8")
    with pytest.raises(ConfigError) as excinfo:
        load_runtime(frozen, overlay_dir)
    assert "allow_open" in str(excinfo.value)


def test_load_config_entrypoint(tmp_path: Path) -> None:
    frozen = make_frozen(tmp_path)
    plain_dir = build_config(tmp_path / "plain")
    plain = load_config(plain_dir, None)
    assert plain.frozen_dir == ""
    runtime = load_config(plain_dir, frozen)
    assert runtime.frozen_dir.endswith("frozen")
