"""scripts/diag_summary.py 的回归测试（设计 §7.4 第 6 条、§7.10 P15）。

D-53：`core_regimes` 曾读取第二代配置中不存在的 `universe.pool.core`，诊断脚本一调用即
`AttributeError`。修复后使用 `universe.candidate_products()`（动态集合，ACTIVE 的超集）。
"""

from __future__ import annotations

import pandas as pd

from scripts import diag_summary


class _Pool:
    """第二代 `PoolCfg` 没有 `core` 字段；只有 candidate_products 由 UniverseCfg 提供。"""


class _Universe:
    pool = _Pool()

    def __init__(self, products):
        self._products = list(products)

    def candidate_products(self):
        return list(self._products)


class _Cfg:
    def __init__(self, products):
        self.universe = _Universe(products)


class _EmptyMarket:
    def __init__(self, *_args, **_kwargs):
        pass

    def signal_frame(self, product):
        return pd.DataFrame()


def test_core_regimes_uses_candidate_products_not_pool_core(monkeypatch):
    """不得再读取 pool.core；空数据品种直接跳过并返回空映射（修复前这里是 AttributeError）。"""
    monkeypatch.setattr(diag_summary, "Market", _EmptyMarket)
    cfg = _Cfg(["a", "b"])
    assert diag_summary.core_regimes(cfg, object(), 20260101) == {}
