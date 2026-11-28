"""评估函数。OpenEvolve 按文件路径加载本文件并调用 evaluate(program_path)；
其他方案（一次性生成、best-of-N、随机搜索）调用 score_source，保证所有方案用同一把尺子。

上下文由环境变量 RSI_EVAL_CONTEXT 指向的 json 给出（OpenEvolve 的评估在子进程里跑）。
每次评估追加一行到 evals.jsonl：这是学习曲线和无效候选统计的唯一来源。
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from rsi.baselines.build import baseline  # noqa: E402
from rsi.eval.scoring import EvalSpec, evaluate as score  # noqa: E402
from rsi.policies.loader import PolicyViolation, load_source  # noqa: E402
from rsi.sim.calibration import load_calibration  # noqa: E402
from rsi.traces.io import load_traces  # noqa: E402

_STATE: dict = {}


def context() -> dict:
    """懒加载：trace、标定、参考策略（Continuum）的评估结果。"""
    path = os.environ["RSI_EVAL_CONTEXT"]
    if _STATE.get("path") != path:
        c = json.loads(Path(path).read_text(encoding="utf-8"))
        spec = EvalSpec(load_traces(c["traces"]), load_calibration(c["calibration"]), c["rates"], c["seeds"],
                        stats_enabled=c.get("stats_enabled", False), n_tasks=c.get("n_tasks"),
                        tool_scale=tuple(tuple(x) for x in c.get("tool_scale", ())))
        ref = score(baseline("continuum", c["ref_params"]), spec)
        _STATE.update(path=path, cfg=c, spec=spec, ref=ref)
    return _STATE


def feedback_text(r: dict, ref: dict) -> str:
    """返回给改代码的大模型的反馈：总分、各档诊断指标、按工具分组的缓存命中。"""
    if not r["per_rate"]:
        return "INVALID: " + "; ".join(r["reasons"])
    lines = []
    if r["reasons"]:
        lines.append("INVALID (score 0): " + "; ".join(r["reasons"][:6]))
    lines.append(f"mean JCT {r['jct_mean']:.1f}s vs reference Continuum {ref['jct_mean']:.1f}s "
                 f"({100 * (r['jct_mean'] - ref['jct_mean']) / ref['jct_mean']:+.1f}%; negative is better)")
    for rate, d in r["per_rate"].items():
        rd = ref["per_rate"][rate]
        lines.append(f"arrival rate {rate}/s: JCT {d['jct_mean']:.1f}s (ref {rd['jct_mean']:.1f}), "
                     f"p99 {d['jct_p99']:.0f}s (ref {rd['jct_p99']:.0f}), queue wait {100 * d['wait_share']:.1f}% of JCT, "
                     f"cache recompute {100 * d['recompute_time_share']:.1f}% of JCT, cache hit rate {d['cache_hit_rate']:.2f}, "
                     f"peak memory {100 * d['mem_peak']:.0f}%, forced evictions {d['forced_evictions']:.0f}")
        lines.append("  cache hit rate by preceding tool: "
                     + ", ".join(f"{t}={v:.2f}" for t, v in d["per_tool_hit_rate"].items()))
    return "\n".join(lines)


def score_source(source: str, arm: str = "", extra: dict | None = None, log: bool = True) -> dict:
    """评估一份策略源码，记一行日志，返回 {valid, jct_mean, combined_score, reasons, feedback, ...}。"""
    st = context()
    t0 = time.time()
    try:
        r = score(load_source(source), st["spec"], st["ref"])
    except PolicyViolation as e:
        r = {"valid": False, "jct_mean": None, "reasons": e.reasons, "per_rate": {}}
    valid = bool(r["valid"])
    rec = {
        "ts": t0, "arm": arm, "valid": valid, "jct_mean": r.get("jct_mean"),
        # 跑完但违规的候选给一半分数，让搜索能分出"差一点"和"差很多"；跑不起来的给 0
        "combined_score": (1.0 if valid else 0.5) * st["ref"]["jct_mean"] / r["jct_mean"] if r.get("jct_mean") else 0.0,
        "reasons": r["reasons"], "n_lines": len(source.splitlines()),
        "eval_seconds": round(time.time() - t0, 3), **(extra or {}),
    }
    log_path = st["cfg"].get("evals_log") if log else None
    if log_path:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({**rec, "source": source}, ensure_ascii=False) + "\n")
    rec["feedback"] = feedback_text(r, st["ref"])
    rec["per_rate"] = r["per_rate"]
    return rec


def evaluate(program_path: str):
    from openevolve.evaluation_result import EvaluationResult

    rec = score_source(Path(program_path).read_text(encoding="utf-8"), arm="evolve")
    metrics = {"combined_score": rec["combined_score"], "valid": 1.0 if rec["valid"] else 0.0}
    if rec["per_rate"]:
        n = len(rec["per_rate"])
        for k in ("cache_hit_rate", "wait_share", "recompute_time_share"):
            metrics[k] = sum(d[k] for d in rec["per_rate"].values()) / n
    return EvaluationResult(metrics=metrics, artifacts={"feedback": rec["feedback"]})
