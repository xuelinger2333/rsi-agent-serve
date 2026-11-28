"""合成 trace 生成器（本机阶段用，上 GPU 后由真实录制的 trace 替换）。

编码 agent 负载：每个仓库有自己的测试耗时和任务长度；bash 的耗时与参数长度相关
（长命令更可能是慢命令），这是留给策略去发现的结构。
drift 负载：函数调用型任务，轮数少、初始提示长、工具耗时分布完全不同。
"""
from __future__ import annotations

import math
import random

MAX_CONTEXT = 16000
SYSTEM_PROMPT = 1800


def _logn(rng: random.Random, median: float, sigma: float) -> float:
    return median * math.exp(rng.gauss(0.0, sigma))


def _coding_tool(rng: random.Random, progress: float, repo: dict):
    """返回 (工具名, 参数长度, 耗时, 工具输出 token 数)。"""
    w = {"read_file": 3.0 - 2.0 * progress, "grep": 2.0 - 1.5 * progress, "edit": 0.5 + 2.0 * progress,
         "bash": 1.5, "run_tests": 0.3 + 2.5 * progress, "install": 0.15 if progress < 0.3 else 0.02}
    tool = rng.choices(list(w), weights=list(w.values()))[0]
    if tool == "read_file":
        return tool, rng.randint(20, 80), _logn(rng, 0.08, 0.5), rng.randint(300, 1500)
    if tool == "grep":
        return tool, rng.randint(15, 60), _logn(rng, 0.3, 0.6), rng.randint(100, 600)
    if tool == "edit":
        return tool, rng.randint(200, 1500), _logn(rng, 0.1, 0.4), rng.randint(30, 80)
    if tool == "bash":
        if rng.random() < 0.6:
            return tool, rng.randint(8, 39), _logn(rng, 0.4, 0.6), rng.randint(50, 400)
        slow = rng.random() < 0.5
        return tool, rng.randint(40, 200), _logn(rng, 8.0 if slow else 0.6, 0.7), rng.randint(100, 800)
    if tool == "run_tests":
        return tool, rng.randint(20, 60), _logn(rng, repo["test_time"], 0.6), rng.randint(200, 1200)
    return tool, rng.randint(20, 80), _logn(rng, 30.0, 0.5), rng.randint(100, 500)


def _fc_tool(rng: random.Random, progress: float, repo: dict):
    tool = rng.choices(["api_call", "web_search", "db_query"], weights=[3, 2, 2])[0]
    if tool == "api_call":
        return tool, rng.randint(50, 300), _logn(rng, 1.5, 0.5), rng.randint(100, 600)
    if tool == "web_search":
        return tool, rng.randint(20, 80), _logn(rng, 4.0, 0.7), rng.randint(500, 2000)
    return tool, rng.randint(40, 200), _logn(rng, 0.3, 0.5), rng.randint(50, 400)


def _task(rng: random.Random, task_id: str, repo: dict, kind: str) -> dict:
    if kind == "coding":
        n = max(3, min(40, int(_logn(rng, 14 * repo["len_mult"], 0.5))))
        base = SYSTEM_PROMPT + rng.randint(0, 1500)
        tool_fn, out_med = _coding_tool, 120
    else:
        n = rng.randint(3, 8)
        base = 3000 + rng.randint(0, 2000)
        tool_fn, out_med = _fc_tool, 70
    turns, ctx, prefix = [], base, 0
    for k in range(n):
        out = max(20, min(800, int(_logn(rng, out_med, 0.6))))
        turn = {"in_tokens": ctx, "out_tokens": out, "prefix_len": prefix,
                "tool": None, "tool_args_len": 0, "tool_time": 0.0}
        if k < n - 1:
            tool, args_len, dur, tool_out = tool_fn(rng, k / max(1, n - 1), repo)
            turn.update(tool=tool, tool_args_len=args_len, tool_time=round(dur, 3))
            prev = ctx + out
            nxt = prev + tool_out
            if nxt + 800 > MAX_CONTEXT:          # 上下文压缩：只有系统提示还能复用
                nxt = int(0.4 * MAX_CONTEXT)
                prefix = min(base, SYSTEM_PROMPT)
            else:
                prefix = prev
            ctx = nxt
        turns.append(turn)
    return {"task_id": task_id, "repo": repo["name"], "kind": kind, "turns": turns}


def generate(split: str, n_tasks: int, seed: int, kind: str = "coding", n_repos: int = 6) -> list[dict]:
    rng = random.Random(f"{split}-{seed}")
    repos = [{"name": f"{split}-repo{i}", "test_time": _logn(rng, 20.0, 0.6),
              "len_mult": _logn(rng, 1.0, 0.25)} for i in range(n_repos)]
    return [_task(rng, f"{split}-{i:03d}", repos[i % n_repos], kind) for i in range(n_tasks)]


SPLITS = {"evolve": (60, "coding"), "select": (30, "coding"), "test": (30, "coding"), "drift": (60, "fc")}


def generate_all(seed: int = 0) -> dict[str, list[dict]]:
    return {name: generate(name, n, seed, kind) for name, (n, kind) in SPLITS.items()}
