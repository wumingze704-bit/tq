"""禁用接口、口径违例与硬编码凭据扫描（R1~R18），任一违规以非 0 退出码结束。

规则页第三节 TqSdk 口径 K1~K16、第八节量化口径 Q2。
migration.pending_checks 中的 R 项输出 PENDING 且不影响退出码（M-升级 第 6 步）。
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[1]
SCAN_DIRS = ("cta", "backtest", "scripts")
SELF_NAME = "check_rules.py"


class Report:
    def __init__(self) -> None:
        self.violations: list[str] = []
        self.warnings: list[str] = []

    def add(self, rule: str, path: str, line: int, msg: str) -> None:
        self.violations.append(f"FAIL {rule} {path}:{line} {msg}")

    def warn(self, rule: str, path: str, line: int, msg: str) -> None:
        self.warnings.append(f"WARN {rule} {path}:{line} {msg}")


def iter_py_files(root: Path):
    for folder in SCAN_DIRS:
        base = root / folder
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.py")):
            if path.name == SELF_NAME:
                continue
            yield path, path.relative_to(root).as_posix()


def read_source(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def parse_ast(path: Path):
    try:
        return ast.parse(read_source(path), filename=str(path))
    except SyntaxError:
        return None


def call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def dotted(alias: ast.alias) -> str:
    return alias.name


def imports_tqsdk(tree: ast.AST | None) -> bool:
    if tree is None:
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(dotted(a).split(".")[0] == "tqsdk" for a in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] == "tqsdk":
                return True
    return False


def identifiers(tree: ast.AST):
    """产出源码中出现的标识符与行号（变量名、属性名、导入名）。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            yield node.id, node.lineno
        elif isinstance(node, ast.Attribute):
            yield node.attr, node.lineno
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                yield dotted(alias), node.lineno


def call_args(call: ast.Call, name: str, position: int):
    for keyword in call.keywords:
        if keyword.arg == name:
            return keyword.value
    if len(call.args) > position:
        return call.args[position]
    return None


def const_value(node):
    return node.value if isinstance(node, ast.Constant) else None


FORBIDDEN_R1 = {"get_kline_data_series", "get_tick_data_series", "DataDownloader",
                "add_risk_rule", "TqKqStock"}
FORBIDDEN_R3 = {"TargetPosTask", "TargetPosScheduler", "Twap"}


def check_identifiers(rep: Report, rel: str, tree) -> None:
    if tree is None:
        return
    for name, line in identifiers(tree):
        base = name.split(".")[-1]
        if base in FORBIDDEN_R1:
            rep.add("R1", rel, line, f"出现禁用接口 {base}")
        if base in FORBIDDEN_R3:
            rep.add("R3", rel, line, f"出现禁用下单工具 {base}")


def check_trading_status(rep: Report, rel: str, text: str) -> None:
    for number, line in enumerate(text.splitlines(), start=1):
        if "get_trading_status" not in line:
            continue
        if rel == "scripts/probe_tqsdk.py" and line.rstrip().endswith("# rules:allow-probe"):
            continue
        rep.add("R2", rel, number, "出现付费接口 get_trading_status")


def check_data_length(rep: Report, rel: str, tree) -> None:
    if tree is None:
        return
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or call_name(node.func) != "get_kline_serial":
            continue
        value = const_value(call_args(node, "data_length", 2))
        if isinstance(value, int) and value > 8000:
            rep.add("R4", rel, node.lineno, f"data_length={value} 超过 8000")


def check_sleep(rep: Report, rel: str, text: str, tree) -> None:
    if not imports_tqsdk(tree):
        return
    for number, line in enumerate(text.splitlines(), start=1):
        if "time.sleep(" not in line:
            continue
        if line.rstrip().endswith("# rules:allow-sleep"):
            continue
        rep.add("R5", rel, number, "导入 tqsdk 的文件中出现 time.sleep(")


PASSWORD_NAMES = {"TQ_AUTH_PASSWORD", "TQ_ACCOUNT_PASSWORD"}


def _target_names(target: ast.AST) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, ast.Attribute):
        return [target.attr]
    if isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant):
        return [str(target.slice.value)]
    if isinstance(target, (ast.Tuple, ast.List)):
        names: list[str] = []
        for item in target.elts:
            names.extend(_target_names(item))
        return names
    return []


def check_credentials(rep: Report, rel: str, tree) -> None:
    if tree is None:
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            value = const_value(node.value)
            if not isinstance(value, str):
                continue
            for target in node.targets:
                for name in _target_names(target):
                    if name in PASSWORD_NAMES:
                        rep.add("R6", rel, node.lineno, f"{name} 被赋值为字符串字面量")
        elif isinstance(node, ast.Call) and call_name(node.func) in {"TqAuth", "TqAccount"}:
            for arg in list(node.args) + [kw.value for kw in node.keywords]:
                if isinstance(const_value(arg), str) and const_value(arg):
                    rep.add("R6", rel, node.lineno,
                            f"{call_name(node.func)} 的参数为字符串字面量")


def check_progress_refs(rep: Report, rel: str, text: str) -> None:
    if not rel.startswith("cta/"):
        return
    for number, line in enumerate(text.splitlines(), start=1):
        if "plan/" in line or "progress/" in line:
            rep.add("R7", rel, number, "cta/ 中引用进度文件路径")


def check_wait_update(rep: Report, rel: str, text: str, tree) -> None:
    if tree is None:
        return
    lines = text.splitlines()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or call_name(node.func) != "wait_update":
            continue
        if any(kw.arg == "deadline" for kw in node.keywords):
            continue
        line_text = lines[node.lineno - 1] if node.lineno - 1 < len(lines) else ""
        if rel == "backtest/verify_tq.py" and line_text.rstrip().endswith("# rules:allow-nodeadline"):
            continue
        rep.add("R8", rel, node.lineno, "wait_update 调用没有 deadline= 关键字参数")


SUBSCRIBE_CALLS = {"get_kline_serial", "get_quote", "get_position", "get_order", "get_account"}
LOOP_EXEMPT_FILES = {"scripts/snapshot_raw.py", "scripts/probe_tqsdk.py",
                     "scripts/discover_products.py"}


class LoopVisitor(ast.NodeVisitor):
    def __init__(self, rep: Report, rel: str, lines: list[str]) -> None:
        self.rep = rep
        self.rel = rel
        self.lines = lines
        self.while_depth = 0

    def visit_While(self, node: ast.While) -> None:
        self.while_depth += 1
        self.generic_visit(node)
        self.while_depth -= 1

    def visit_Call(self, node: ast.Call) -> None:
        if self.while_depth > 0 and call_name(node.func) in SUBSCRIBE_CALLS:
            line_text = self.lines[node.lineno - 1] if node.lineno - 1 < len(self.lines) else ""
            exempt = (self.rel in LOOP_EXEMPT_FILES
                      and line_text.rstrip().endswith("# rules:allow-loop-subscribe"))
            if not exempt:
                self.rep.add("R9", self.rel, node.lineno,
                             f"while 循环体内重复订阅 {call_name(node.func)}")
        self.generic_visit(node)


def check_loop_subscribe(rep: Report, rel: str, text: str, tree) -> None:
    if tree is None:
        return
    LoopVisitor(rep, rel, text.splitlines()).visit(tree)


LOOKAHEAD_PATTERNS = ["iloc[-1]", ".shift(-", "center=True", "bfill"]
LOOKAHEAD_FILES = {"cta/indicators.py", "cta/regime.py"}


def check_lookahead(rep: Report, rel: str, text: str) -> None:
    if not (rel.startswith("cta/strategies/") or rel in LOOKAHEAD_FILES):
        return
    for number, line in enumerate(text.splitlines(), start=1):
        for pattern in LOOKAHEAD_PATTERNS:
            if pattern in line:
                rep.add("R10", rel, number, f"出现前视/回填用法 {pattern}")


def check_finished(rep: Report, rel: str, text: str, tree) -> None:
    if not rel.startswith("cta/") or tree is None:
        return
    lines = text.splitlines()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        end = getattr(node, "end_lineno", None) or node.lineno
        segment = "\n".join(lines[node.lineno - 1:end])
        if "FINISHED" in segment and "volume_left" not in segment:
            rep.add("R11", rel, node.lineno, f"函数 {node.name} 使用 FINISHED 但未检查 volume_left")


ACCOUNT_TOKENS = ["TqSim(", "TqKq(", "TqAccount(", "TqBacktest("]
ORDER_TOKENS = ["insert_order(", "cancel_order("]
ALLOW_ACCOUNT_FILES = {
    "cta/broker/tq.py", "backtest/verify_tq.py", "scripts/probe_tqsdk.py",
    "scripts/snapshot_raw.py", "scripts/sync_data.py", "scripts/net_preflight.py",
    "scripts/discover_products.py",
}
ALLOW_ORDER_FILES = {"cta/broker/tq.py"}


def check_account_usage(rep: Report, rel: str, text: str) -> None:
    for number, line in enumerate(text.splitlines(), start=1):
        for token in ACCOUNT_TOKENS:
            if token in line and rel not in ALLOW_ACCOUNT_FILES:
                rep.add("R12", rel, number, f"{token.rstrip('(')} 只允许出现在撮合端适配模块")
        # TqScenario 的试算下单不是真实委托（设计 §3.1 保证金试算），不计入 R12。
        order_text = line.replace("scenario_insert_order(", "")
        for token in ORDER_TOKENS:
            if token in order_text and rel not in ALLOW_ORDER_FILES:
                rep.add("R12", rel, number, f"{token.rstrip('(')} 只允许出现在 cta/broker/tq.py")


def check_insert_order(rep: Report, rel: str, tree) -> None:
    if tree is None:
        return
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or call_name(node.func) != "insert_order":
            continue
        symbol = const_value(call_args(node, "symbol", 0))
        if isinstance(symbol, str) and symbol.startswith("KQ."):
            rep.add("R13", rel, node.lineno, f"insert_order 的 symbol 为 {symbol}")
        volume = const_value(call_args(node, "volume", 3))
        if isinstance(volume, int) and volume != 1:
            rep.add("R13", rel, node.lineno, f"insert_order 的 volume 为 {volume}，只能为 1")


KILL_PATTERNS = ["Stop-Process", "taskkill /IM", "pkill", "killall"]


def check_kill(rep: Report, rel: str, text: str) -> None:
    for number, line in enumerate(text.splitlines(), start=1):
        for pattern in KILL_PATTERNS:
            if pattern in line:
                rep.add("R14", rel, number, f"出现批量结束进程的用法 {pattern}")
        if "taskkill /PID" in line and rel != "scripts/guard_run.py":
            rep.add("R14", rel, number, "只有 scripts/guard_run.py 可按 PID 结束进程")


def check_kline_scope(rep: Report, rel: str, text: str, tree) -> None:
    if rel == "scripts/probe_tqsdk.py":
        pass
    elif tree is not None:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or call_name(node.func) != "get_kline_serial":
                continue
            duration = const_value(call_args(node, "duration", 1))
            if isinstance(duration, int) and duration not in {3600, 86400}:
                rep.add("R15", rel, node.lineno, f"get_kline_serial 的 duration={duration} 不在 3600/86400")
    if rel.startswith("cta/") and "get_tick_serial" in text:
        rep.add("R15", rel, 1, "cta/ 中出现 get_tick_serial")


PRODUCT_CODE = re.compile(r"^[A-Za-z]{1,2}$")


def check_product_whitelist(rep: Report, rel: str, tree) -> None:
    """R17：cta/strategies/ 中出现品种代码字符串字面量列表（疑似品种白名单，规则页 C3a）。"""
    if tree is None or not rel.startswith("cta/strategies/"):
        return
    for node in ast.walk(tree):
        if not isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            continue
        if len(node.elts) < 3:
            continue
        values = [const_value(elt) for elt in node.elts]
        if not all(isinstance(v, str) and PRODUCT_CODE.match(v) for v in values):
            continue
        if len({str(v).lower() for v in values}) < 3:
            continue
        rep.add("R17", rel, node.lineno, f"疑似品种白名单 {values}")


TRADE_WINDOW_TOKEN = 'trading_day"] >='


def check_trade_window_filter(rep: Report, rel: str, text: str) -> None:
    """R18：按 trade_start / oos_start 过滤信号或指标输入（预热与样本边界，规则页 Q2）。"""
    if not (rel.startswith("backtest/") or rel.startswith("cta/")):
        return
    for number, line in enumerate(text.splitlines(), start=1):
        if TRADE_WINDOW_TOKEN not in line or "start" not in line:
            continue
        if line.rstrip().endswith("# rules:allow-trade-window"):
            continue
        rep.add("R18", rel, number, "按 trade_start 过滤信号/指标输入（规则页 Q2）")


def check_warns(rep: Report, rel: str, text: str, tree) -> None:
    if imports_tqsdk(tree) or rel.startswith("cta/data/"):
        for number, line in enumerate(text.splitlines(), start=1):
            if "pd.to_datetime(" in line and 'unit="ns"' not in line and "unit='ns'" not in line:
                rep.warn("R16", rel, number, "pd.to_datetime( 没有 unit=\"ns\"")
    if rel.startswith("cta/data/") or rel.startswith("scripts/"):
        for number, line in enumerate(text.splitlines(), start=1):
            if "expired=False" in line:
                rep.warn("R16", rel, number, "出现 expired=False")


def scan(root: Path) -> Report:
    rep = Report()
    for path, rel in iter_py_files(root):
        text = read_source(path)
        tree = parse_ast(path)
        check_identifiers(rep, rel, tree)
        check_trading_status(rep, rel, text)
        check_data_length(rep, rel, tree)
        check_sleep(rep, rel, text, tree)
        check_credentials(rep, rel, tree)
        check_progress_refs(rep, rel, text)
        check_wait_update(rep, rel, text, tree)
        check_loop_subscribe(rep, rel, text, tree)
        check_lookahead(rep, rel, text)
        check_finished(rep, rel, text, tree)
        check_account_usage(rep, rel, text)
        check_insert_order(rep, rel, tree)
        check_kill(rep, rel, text)
        check_kline_scope(rep, rel, text, tree)
        check_product_whitelist(rep, rel, tree)
        check_trade_window_filter(rep, rel, text)
        check_warns(rep, rel, text, tree)
    return rep


def pending_rule_codes(root: Path) -> set[str]:
    """migration.pending_checks 中仍待修的 R 项（stage == build 且 owner_check 未 pass）。"""
    path = root / "progress" / "ledger.json"
    if not path.exists():
        return set()
    try:
        ledger = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    if ledger.get("stage") != "build":
        return set()
    codes: set[str] = set()
    for item in (ledger.get("migration") or {}).get("pending_checks") or []:
        code = str(item.get("check") or "")
        if not code.startswith("R"):
            continue
        task = (ledger.get("tasks") or {}).get(str(item.get("owner_task"))) or {}
        if (task.get("checks") or {}).get(str(item.get("owner_check"))) != "pass":
            codes.add(code)
    return codes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TqSdk 口径与凭据扫描 R1~R18")
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="工程根目录（默认 future/）")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    rep = scan(root)
    pending = pending_rule_codes(root)
    active: list[str] = []
    deferred: list[str] = []
    for line in rep.violations:
        code = line.split()[1] if line.startswith("FAIL ") else ""
        (deferred if code in pending else active).append(line)
    for line in active:
        print(line)
    for line in deferred:
        print("PENDING " + line[len("FAIL "):])
    for line in rep.warnings:
        print(line)
    print(f"check_rules: 违规 {len(active)} 条，PENDING {len(deferred)} 条，警告 {len(rep.warnings)} 条")
    return 0 if not active else 1


if __name__ == "__main__":
    raise SystemExit(main())


