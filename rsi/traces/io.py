"""trace 格式：jsonl，每行一个任务。

{"task_id": str, "repo": str, "kind": str,
 "turns": [{"in_tokens": int, "out_tokens": int, "prefix_len": int,
            "tool": str|null, "tool_args_len": int, "tool_time": float}, ...]}

不记录内容。最后一轮没有工具（tool 为 null）。prefix_len 是与上一轮上下文的公共前缀长度。
"""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path


def load_traces(path: str | Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def save_traces(path: str | Path, tasks: list[dict]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for t in tasks:
            f.write(json.dumps(t, ensure_ascii=False, separators=(",", ":")) + "\n")


def file_sha(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12]


def make_workload(tasks: list[dict], rate: float, seed: int, n_tasks: int | None = None,
                  rate_schedule=None) -> list[tuple[float, dict]]:
    """泊松到达。rate_schedule: [(起始任务序号, 到达率)]，用于并发突增场景。"""
    rng = random.Random(seed)
    order = list(tasks)
    rng.shuffle(order)
    if n_tasks is not None:
        order = [order[i % len(order)] for i in range(n_tasks)]
    t, out = 0.0, []
    for i, task in enumerate(order):
        r = rate
        for start, rr in rate_schedule or ():
            if i >= start:
                r = rr
        t += rng.expovariate(r)
        out.append((t, task if n_tasks is None else {**task, "task_id": f"{task['task_id']}#{i}"}))
    return out


def tool_stats(tasks: list[dict]) -> dict[str, dict]:
    """每类工具的耗时统计，供 Continuum 离线拟合、以及写进给大模型的提示词。"""
    by: dict[str, list[float]] = {}
    for t in tasks:
        for turn in t["turns"]:
            if turn.get("tool"):
                by.setdefault(turn["tool"], []).append(turn["tool_time"])
    out = {}
    for tool, xs in sorted(by.items()):
        xs.sort()
        q = lambda p: xs[min(len(xs) - 1, int(p * len(xs)))]
        out[tool] = {"n": len(xs), "mean": sum(xs) / len(xs), "p50": q(0.5), "p75": q(0.75),
                     "p90": q(0.9), "p99": q(0.99), "max": xs[-1]}
    return out
