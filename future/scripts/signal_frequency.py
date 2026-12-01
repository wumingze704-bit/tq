"""预登记用信号频率测算（任务 4 第 2 步）：只统计研究期前 24 个月的信号数量，不看盈亏。

用法：`python scripts/signal_frequency.py --strategies A --scale normal --start 20220303 --end 20240229 \
      --out progress/rounds/R-A_freq.json`

实现：用本地回测引擎驱动真实策略（与回测同一上下文），只记录策略产出的 ENTRY 信号，
不读取任何盈亏指标；因此可用于"先预登记、后出结果"的笔数测算。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtest.costs import CostModel  # noqa: E402
from backtest.engine import BacktestEngine  # noqa: E402
from backtest.run import build_strategies  # noqa: E402
from cta.config import build_from_raw, read_config_dir  # noqa: E402
from cta.data.store import KlineStore  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="研究期前 24 个月信号频率测算（不计试验）")
    parser.add_argument("--strategies", default="A")
    parser.add_argument("--scale", default="normal")
    parser.add_argument("--start", type=int, default=20220303)
    parser.add_argument("--end", type=int, default=20240229)
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)

    cfg = build_from_raw(read_config_dir(ROOT / "config"), source=str(ROOT / "config"))
    names = [item.strip() for item in str(args.strategies).split(",") if item.strip()]
    strategies = build_strategies(cfg, names, args.scale)
    recorded: list[dict] = []
    for strategy in strategies:
        original = strategy.on_bar

        def capture(ctx, bar, _original=original, _strategy=strategy):
            signals = _original(ctx, bar)
            for signal in signals:
                recorded.append(
                    {
                        "strategy": signal.strategy,
                        "product": signal.product,
                        "kind": signal.kind,
                        "direction": int(signal.direction),
                        "bar_datetime": int(signal.bar_datetime),
                    }
                )
            return signals

        strategy.on_bar = capture  # type: ignore[method-assign]

    store = KlineStore(ROOT / "data")
    engine = BacktestEngine(
        cfg,
        store,
        strategies,
        cost=CostModel(cfg.costs, "base"),
        data_end=int(args.end),
        data_start=int(args.start),
    )
    engine.run()
    entries = [item for item in recorded if item["kind"] == "ENTRY"]
    from datetime import date

    start_date = date(int(args.start) // 10000, int(args.start) // 100 % 100, int(args.start) % 100)
    end_date = date(int(args.end) // 10000, int(args.end) // 100 % 100, int(args.end) % 100)
    months = max(1.0, (end_date - start_date).days / 30.44)
    per_product: dict[str, int] = {}
    for item in entries:
        per_product[item["product"]] = per_product.get(item["product"], 0) + 1
    report = {
        "strategies": names,
        "scale": args.scale,
        "start": int(args.start),
        "end": int(args.end),
        "months": round(months, 2),
        "entry_signals": len(entries),
        "signals_per_month": round(len(entries) / months, 2),
        "per_product": dict(sorted(per_product.items())),
        "products": list(engine.products),
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        target = ROOT / args.out
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
