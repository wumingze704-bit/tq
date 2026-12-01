"""配置加载、结构校验与不可变约束（设计 §2.5、§1.6；规则页第四节 C2–C7）。"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from cta import config as cfgmod
from cta.config import ConfigError, load_config, load_research, load_runtime, validate_constraints

ROOT = Path(__file__).resolve().parents[1]
FILES = ("settings.toml", "universe.toml", "strategies.toml", "costs.toml")


def original(name: str) -> str:
    return (ROOT / "config" / name).read_text(encoding="utf-8")


def set_key(text: str, section: str, key: str, value: str) -> str:
    """把 `[section]` 中 `key = ...` 替换为 `key = value`（section 可带方括号）。"""
    header = f"[{section.strip('[]')}]"
    lines = text.splitlines()
    inside = False
    done = False
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            inside = stripped == header
        if inside and not done and "=" in stripped and stripped.split("=", 1)[0].strip() == key:
            out.append(f"{key} = {value}")
            done = True
            continue
        out.append(line)
    assert done, f"未找到 {header}.{key}"
    return "\n".join(out) + "\n"


def drop_key(text: str, section: str, key: str) -> str:
    header = f"[{section.strip('[]')}]"
    lines = text.splitlines()
    inside = False
    done = False
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            inside = stripped == header
        if inside and not done and "=" in stripped and stripped.split("=", 1)[0].strip() == key:
            done = True
            continue
        out.append(line)
    assert done, f"未找到 {header}.{key}"
    return "\n".join(out) + "\n"


def add_key(text: str, section: str, line: str) -> str:
    header = f"[{section.strip('[]')}]"
    lines = text.splitlines()
    done = False
    out: list[str] = []
    for item in lines:
        out.append(item)
        if not done and item.strip() == header:
            out.append(line)
            done = True
    assert done, f"未找到 {header}"
    return "\n".join(out) + "\n"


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


def test_valid_config_loads() -> None:
    cfg = load_research(ROOT / "config")
    assert cfg.settings.runtime.mode in cfgmod.MODES
    assert len(cfg.universe.products) == 17
    assert set(cfg.strategies.strategies) == set(cfgmod.STRATEGY_NAMES)
    assert len(cfg.costs.products) == 17
    assert cfg.universe.enabled_products() == cfg.universe.pool.core
    assert cfg.strategies.strategies["E"].enabled is False


def test_frozen_files_cover_design_list() -> None:
    assert "config/settings.toml" in cfgmod.FROZEN_FILES
    assert "CANDIDATE.json" in cfgmod.FROZEN_FILES
    assert "cta/data/roll.py" in cfgmod.FROZEN_FILES
    assert all("*" not in name for name in cfgmod.FROZEN_FILES)


def test_limit_pct_values_are_nan_or_ratio() -> None:
    cfg = load_research(ROOT / "config")
    for product in cfg.universe.products.values():
        assert math.isnan(product.limit_pct) or 0 < product.limit_pct < 1


def test_validate_constraints_accepts_current_config() -> None:
    validate_constraints(load_research(ROOT / "config"))


@pytest.mark.parametrize(
    ("mutator", "constraint"),
    [
        (lambda t: set_key(t, "[position]", "lots_per_product", "2"), "C2"),
        (lambda t: set_key(t, "[position]", "caution_max_products", "5"), "C3"),
        (lambda t: set_key(t, "[position]", "conditional_max_products", "5"), "C3"),
        (lambda t: set_key(t, "[risk]", "margin_target_pct", "0.5"), "C3"),
        (lambda t: set_key(t, "[risk]", "margin_hard_pct", "0.6"), "C3"),
        (lambda t: set_key(t, "[risk]", "per_lot_margin_cap", "6000"), "C4"),
        (lambda t: set_key(t, "[risk]", "per_trade_cap", "700"), "C4"),
        (lambda t: set_key(t, "[risk]", "per_trade_pct", "0.03"), "C4"),
        (lambda t: set_key(t, "[risk]", "caution_r_max", "700"), "C4"),
        (lambda t: set_key(t, "[stops]", "initial_atr_mult", "2.5"), "C5"),
        (lambda t: set_key(t, "[stops]", "min_initial_atr_mult", "0.5"), "C5"),
        (lambda t: set_key(t, "[stops]", "breakeven_r", "1.6"), "C5"),
        (lambda t: set_key(t, "[stops]", "chandelier_atr_mult", "3.0"), "C5"),
        (lambda t: set_key(t, "[guard]", "caution_dd", "0.08"), "C6"),
        (lambda t: set_key(t, "[guard]", "halt_dd", "0.13"), "C6"),
        (lambda t: set_key(t, "[guard]", "flatten_dd", "0.19"), "C6"),
        (lambda t: set_key(t, "[guard]", "recover_dd", "0.08"), "C6"),
        (lambda t: set_key(t, "[risk]", "heat_pct", "0.09"), "heat_pct"),
        (lambda t: set_key(t, "[risk]", "caution_heat_pct", "0.09"), "caution_heat_pct"),
    ],
)
def test_settings_constraints_rejected(tmp_path: Path, mutator, constraint: str) -> None:
    directory = build_config(tmp_path, settings=mutator)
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


def test_unknown_key_rejected(tmp_path: Path) -> None:
    directory = build_config(tmp_path, settings=lambda t: add_key(t, "[risk]", "bogus_key = 1"))
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "未知键" in str(excinfo.value)


def test_missing_key_rejected(tmp_path: Path) -> None:
    directory = build_config(tmp_path, settings=lambda t: drop_key(t, "[risk]", "per_trade_cap"))
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "缺失键" in str(excinfo.value)


def test_type_error_rejected(tmp_path: Path) -> None:
    directory = build_config(tmp_path, settings=lambda t: set_key(t, "[risk]", "per_trade_cap", '"600"'))
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "类型错误" in str(excinfo.value)


def test_nan_not_allowed_outside_allowed_fields(tmp_path: Path) -> None:
    directory = build_config(tmp_path, settings=lambda t: set_key(t, "[risk]", "min_stop_atr", "nan"))
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "nan" in str(excinfo.value)


def test_unknown_product_rejected(tmp_path: Path) -> None:
    directory = build_config(tmp_path, universe=lambda t: add_key(t, "[products.FG]", "extra = 1"))
    with pytest.raises(ConfigError) as excinfo:
        load_research(directory)
    assert "未知键" in str(excinfo.value)


def test_costs_missing_product_rejected(tmp_path: Path) -> None:
    directory = build_config(tmp_path, universe=lambda t: set_key(t, "[pool]", "core", '["c", "extra"]'))
    with pytest.raises(ConfigError):
        load_research(directory)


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
            target.write_text((ROOT / name).read_text(encoding="utf-8"), encoding="utf-8")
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


def test_overlay_tighten_ok(tmp_path: Path) -> None:
    frozen = make_frozen(tmp_path)
    overlay_dir = tmp_path / "overlay"
    overlay_dir.mkdir()
    (overlay_dir / "overlay_a.toml").write_text(
        '[position]\nmax_products_cap = 2\n\n[strategies.A]\nallow_open = false\nmax_scale = "conservative"\n\n'
        '[universe]\ndisable_products = ["SA"]\n',
        encoding="utf-8",
    )
    cfg = load_runtime(frozen, overlay_dir)
    assert cfg.settings.position.max_products_cap == 2
    assert cfg.strategies.strategies["A"].allow_open is False
    assert cfg.strategies.strategies["A"].scale == "conservative"
    assert "SA" in cfg.universe.pool.disable_products
    assert "SA" not in cfg.universe.enabled_products()
    assert len(cfg.overlays) == 1


def test_overlay_loosen_rejected(tmp_path: Path) -> None:
    frozen = make_frozen(tmp_path)
    overlay_dir = tmp_path / "overlay"
    overlay_dir.mkdir()
    (overlay_dir / "overlay_a.toml").write_text("[position]\nmax_products_cap = 2\n", encoding="utf-8")
    (overlay_dir / "overlay_b.toml").write_text("[position]\nmax_products_cap = 3\n", encoding="utf-8")
    with pytest.raises(ConfigError) as excinfo:
        load_runtime(frozen, overlay_dir)
    assert "只能收紧" in str(excinfo.value)


def test_overlay_non_whitelist_rejected(tmp_path: Path) -> None:
    frozen = make_frozen(tmp_path)
    overlay_dir = tmp_path / "overlay"
    overlay_dir.mkdir()
    (overlay_dir / "overlay_a.toml").write_text("[risk]\nper_trade_cap = 500\n", encoding="utf-8")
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


def test_overlay_scale_only_conservative(tmp_path: Path) -> None:
    frozen = make_frozen(tmp_path)
    overlay_dir = tmp_path / "overlay"
    overlay_dir.mkdir()
    (overlay_dir / "overlay_a.toml").write_text('[strategies.B]\nmax_scale = "aggressive"\n', encoding="utf-8")
    with pytest.raises(ConfigError) as excinfo:
        load_runtime(frozen, overlay_dir)
    assert "保守" in str(excinfo.value)


def test_load_config_entrypoint(tmp_path: Path) -> None:
    frozen = make_frozen(tmp_path)
    plain_dir = build_config(tmp_path / "plain")
    plain = load_config(plain_dir, None)
    assert plain.frozen_dir == ""
    runtime = load_config(plain_dir, frozen)
    assert runtime.frozen_dir.endswith("frozen")

