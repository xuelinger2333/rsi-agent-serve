"""策略加载器与硬约束检查。

四条硬约束：
  1. 只用标准库白名单，不做网络和文件访问 —— AST 检查 + 受限 builtins
  2. 单次调用不超过 1 毫秒               —— 模拟器计时，scoring 判定
  3. 只能读写 stats，不能改其他状态       —— 状态对象是冻结的；运行前后对模块全局和实例做快照比对
  4. 代码不超过 200 行                   —— 这里检查

这是防止进化出的代码走偏的约束检查，不是安全沙箱。
"""
from __future__ import annotations

import ast
import builtins
import hashlib
import pickle
import pprint
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

MAX_LINES = 200
ALLOWED_IMPORTS = {"math", "statistics", "collections", "typing", "heapq", "bisect",
                   "itertools", "functools", "random", "operator"}
BANNED_NAMES = {"open", "exec", "eval", "compile", "__import__", "globals", "locals", "vars",
                "getattr", "setattr", "delattr", "input", "print", "breakpoint", "exit", "quit",
                "help", "memoryview", "type", "object", "super", "dir", "id"}
_SAFE_BUILTINS = ["abs", "min", "max", "sum", "len", "range", "int", "float", "str", "bool",
                  "dict", "list", "tuple", "set", "frozenset", "sorted", "enumerate", "zip",
                  "map", "filter", "any", "all", "round", "isinstance", "pow", "divmod",
                  "reversed", "iter", "next", "slice", "hasattr", "staticmethod", "property",
                  "Exception", "ValueError", "KeyError", "TypeError", "ZeroDivisionError",
                  "IndexError", "StopIteration", "ArithmeticError", "OverflowError",
                  "__build_class__"]
REQUIRED_METHODS = ("on_turn_complete", "on_turn_arrival", "priority")


class PolicyViolation(Exception):
    def __init__(self, reasons: list[str]):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


def static_check(source: str) -> list[str]:
    """返回违规原因列表，空列表表示通过。"""
    reasons: list[str] = []
    n_lines = len(source.splitlines())
    if n_lines > MAX_LINES:
        reasons.append(f"too_long: {n_lines} lines > {MAX_LINES}")
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return reasons + [f"syntax_error: {e.msg} (line {e.lineno})"]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] not in ALLOWED_IMPORTS:
                    reasons.append(f"banned_import: {a.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level or (node.module or "").split(".")[0] not in ALLOWED_IMPORTS:
                reasons.append(f"banned_import: {node.module}")
        elif isinstance(node, ast.Name) and node.id in BANNED_NAMES:
            reasons.append(f"banned_name: {node.id}")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            reasons.append(f"banned_dunder_attr: {node.attr}")
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            reasons.append("banned_global_statement")
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    if "Policy" not in classes:
        reasons.append("missing_class: Policy")
    else:
        methods = {n.name for n in classes["Policy"].body if isinstance(n, ast.FunctionDef)}
        for m in REQUIRED_METHODS:
            if m not in methods:
                reasons.append(f"missing_method: {m}")
    return sorted(set(reasons))


def _restricted_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name.split(".")[0] not in ALLOWED_IMPORTS:
        raise ImportError(f"import of {name!r} is not allowed in a policy")
    return builtins.__import__(name, globals, locals, fromlist, level)


def _snapshot(obj_dict: dict) -> bytes:
    items = {k: v for k, v in obj_dict.items()
             if not k.startswith("__") and not callable(v) and not isinstance(v, ModuleType)}
    try:
        return pickle.dumps(sorted(items.items(), key=lambda kv: kv[0]))
    except Exception:
        return repr(sorted(items.items(), key=lambda kv: kv[0])).encode()


@dataclass
class LoadedPolicy:
    path: str
    source: str
    sha: str
    module_ns: dict
    trusted: bool

    def new(self):
        """每次模拟用一个新实例。"""
        return self.module_ns["Policy"]()

    def state_snapshot(self, instance) -> bytes:
        return _snapshot(self.module_ns) + b"|" + _snapshot(getattr(instance, "__dict__", {}))


def load_source(source: str, *, params: dict | None = None, trusted: bool = False,
                path: str = "<string>") -> LoadedPolicy:
    if not trusted:
        reasons = static_check(source)
        if reasons:
            raise PolicyViolation(reasons)
    ns: dict = {"__name__": "rsi_policy"}
    if trusted:
        ns["__builtins__"] = builtins.__dict__
    else:
        safe = {k: getattr(builtins, k) for k in _SAFE_BUILTINS}
        safe["__import__"] = _restricted_import
        ns["__builtins__"] = safe
    try:
        exec(compile(source, path, "exec"), ns)
    except Exception as e:
        raise PolicyViolation([f"import_failed: {type(e).__name__}: {e}"])
    if params is not None:
        if not isinstance(ns.get("PARAMS"), dict):
            raise PolicyViolation(["params_given_but_no_PARAMS_dict"])
        ns["PARAMS"].update(params)
    try:
        inst = ns["Policy"]()
    except Exception as e:
        raise PolicyViolation([f"init_failed: {type(e).__name__}: {e}"])
    for m in REQUIRED_METHODS:
        if not callable(getattr(inst, m, None)):
            raise PolicyViolation([f"missing_method: {m}"])
    return LoadedPolicy(path=path, source=source, sha=hashlib.sha256(source.encode()).hexdigest()[:12],
                        module_ns=ns, trusted=trusted)


def load_policy(path: str | Path, *, params: dict | None = None, trusted: bool = False) -> LoadedPolicy:
    path = Path(path)
    return load_source(path.read_text(encoding="utf-8"), params=params, trusted=trusted, path=str(path))


def render_with_params(source: str, params: dict) -> str:
    """把 `PARAMS = {...}` 这条赋值替换成给定参数，得到一份自包含的策略文件。"""
    tree = ast.parse(source)
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "PARAMS"):
            merged = dict(ast.literal_eval(node.value))
            merged.update(params)
            lines = source.splitlines()
            new = "PARAMS = " + pprint.pformat(merged, width=100, sort_dicts=True)
            return "\n".join(lines[:node.lineno - 1] + new.splitlines() + lines[node.end_lineno:]) + "\n"
    raise ValueError("no PARAMS assignment found")
