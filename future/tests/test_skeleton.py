"""工程骨架自检：导入 cta、backtest、scripts 下的全部模块，任一导入失败即测试失败。

设计 §2.4 目录结构。
"""

import importlib

MODULES = [
    "cta",
    "cta.app",
    "cta.config",
    "cta.models",
    "cta.clock",
    "cta.indicators",
    "cta.regime",
    "cta.universe",
    "cta.data",
    "cta.data.store",
    "cta.data.sync",
    "cta.data.roll",
    "cta.data.bars",
    "cta.data.term",
    "cta.strategies",
    "cta.strategies.base",
    "cta.strategies.a_breakout",
    "cta.strategies.b_pullback",
    "cta.strategies.c_squeeze",
    "cta.strategies.d_meanrev",
    "cta.strategies.e_xsmom",
    "cta.strategies.g_ma_ladder",
    "cta.strategies.i_carry",
    "cta.strategies.k_keltner_fade",
    "cta.portfolio",
    "cta.risk",
    "cta.guard",
    "cta.stops",
    "cta.fuse",
    "cta.execution",
    "cta.broker",
    "cta.broker.base",
    "cta.broker.tq",
    "cta.broker.sim",
    "cta.state",
    "cta.alert",
    "cta.control",
    "cta.report",
    "backtest",
    "backtest.engine",
    "backtest.costs",
    "backtest.metrics",
    "backtest.walkforward",
    "backtest.montecarlo",
    "backtest.verify_tq",
    "backtest.run",
    "scripts.probe_tqsdk",
    "scripts.discover_products",
    "scripts.snapshot_raw",
    "scripts.sync_data",
    "scripts.export_journal",
    "scripts.check_rules",
    "scripts.verify_progress",
    "scripts.guard_run",
    "scripts.job",
    "scripts.net_preflight",
    "scripts.supervise",
    "scripts.healthcheck",
    "scripts.ctl",
]


def test_import_all_modules():
    for name in MODULES:
        module = importlib.import_module(name)
        assert module is not None, name
