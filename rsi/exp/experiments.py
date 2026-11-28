"""各实验的实现。每个函数拿到 RunContext，写 ctx.metrics（含 headline）和 summary.md。"""
from __future__ import annotations

import csv
import io
import random
import statistics

from rsi.baselines.build import baseline, fit_continuum, sample_parametric, tune_continuum, tune_oracle
from rsi.eval.scoring import EvalSpec, evaluate
from rsi.exp.runner import RunContext, experiment
from rsi.paths import BASELINE_DIR
from rsi.policies.loader import render_with_params
from rsi.traces.io import tool_stats


def _seeds(ctx: RunContext) -> list[int]:
    return [1000 * ctx.seed + i for i in range(ctx.cfg["arrival_seeds"])]


def _slim(r: dict) -> dict:
    """评估结果去掉逐次运行的明细，保留每档到达率的汇总。"""
    return {k: v for k, v in r.items() if k != "runs"}


def _table(header: list[str], rows: list[list]) -> str:
    f = lambda v: f"{v:.2f}" if isinstance(v, float) else str(v)
    return "\n".join(["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
                     + ["| " + " | ".join(f(v) for v in r) + " |" for r in rows])


@experiment("P0_headroom")
def p0_headroom(ctx: RunContext) -> None:
    """预先检查：这个场景有没有可进化的空间（Q1）。逐档到达率分别测量。

    每档给出三个数：
      已知提升  已知最好的策略（理想策略、随机策略里最好的有效者）比调参 Continuum 低多少
      理论上限  调参 Continuum 下排队等待 + 缓存重算占完成时间的比例，策略最多只能省掉这么多
      分散度    随机合法策略的 (最大-最小)/中位数
    判定：已知提升 >= 5% 为“有空间”；已知提升不到但理论上限 >= 5% 为“不确定”；否则“没有空间”。
    """
    cfg, seeds = ctx.cfg, _seeds(ctx)
    evolve = ctx.traces("evolve")
    n_tasks = cfg.get("n_tasks")
    tools = sorted(tool_stats(evolve))
    fitted = fit_continuum(evolve)
    names = ["vllm_default", "fixed_ttl", "continuum", "continuum_tuned", "autellix", "oracle"]
    per_rate, rows = {}, []
    for rate in cfg["rates"]:
        spec = EvalSpec(evolve, ctx.calib, [rate], seeds, n_tasks=n_tasks)
        ospec = EvalSpec(evolve, ctx.calib, [rate], seeds, n_tasks=n_tasks, oracle=True)
        ref = evaluate(baseline("continuum", fitted), spec)
        res = {"vllm_default": evaluate(baseline("vllm_default"), spec, ref),
               "fixed_ttl": evaluate(baseline("fixed_ttl"), spec, ref),
               "continuum": ref,
               "autellix": evaluate(baseline("autellix"), spec, ref)}
        tuned_params, res["continuum_tuned"], _ = tune_continuum(evolve, spec, ref, cfg["tune_trials"], ctx.seed)
        oracle_params, res["oracle"] = tune_oracle(ospec, ref)
        rng = random.Random(f"p0-{ctx.seed}-{rate}")
        rand = [evaluate(baseline("parametric", sample_parametric(rng, tools)), spec, ref)
                for _ in range(cfg["random_policies"])]
        rj = sorted(r["jct_mean"] for r in rand)
        valid_rj = [r["jct_mean"] for r in rand if r["valid"]]
        tuned = res["continuum_tuned"]["jct_mean"]
        best_known = min([res["oracle"]["jct_mean"]] + valid_rj)
        d = res["continuum_tuned"]["per_rate"][str(rate)]
        known = 100.0 * (tuned - best_known) / tuned
        cap = 100.0 * (d["wait_share"] + d["recompute_time_share"])
        info = {
            "jct": {n: res[n]["jct_mean"] for n in names},
            "valid": {n: res[n]["valid"] for n in names},
            "oracle_gap_pct": 100.0 * (tuned - res["oracle"]["jct_mean"]) / tuned,
            "known_gap_pct": known, "cap_pct": cap,
            "verdict": "有空间" if known >= 5 else ("不确定" if cap >= 5 else "没有空间"),
            "random": {"n": len(rj), "n_valid": len(valid_rj), "min": rj[0],
                       "median": statistics.median(rj), "max": rj[-1],
                       "spread_pct": 100.0 * (rj[-1] - rj[0]) / statistics.median(rj),
                       "n_beating_tuned": sum(j < tuned for j in valid_rj)},
            "tuned_diag": {k: d[k] for k in ("wait_share", "recompute_time_share", "tool_time_share",
                                              "cache_hit_rate", "mem_util", "mem_peak", "jct_p99")},
            "tuned_params": tuned_params, "oracle_params": oracle_params,
        }
        per_rate[str(rate)] = info
        rows.append([rate] + [info["jct"][n] for n in names]
                    + [known, cap, info["random"]["spread_pct"], 100 * d["mem_peak"], info["verdict"]])
        ctx.log(f"rate={rate}: tuned={tuned:.1f}s known_gap={known:.1f}% cap={cap:.1f}% -> {info['verdict']}")
    verdicts = [i["verdict"] for i in per_rate.values()]
    best_rate = max(per_rate, key=lambda r: per_rate[r]["known_gap_pct"])
    top = per_rate[best_rate]
    overall = ("有空间" if "有空间" in verdicts else "不确定" if "不确定" in verdicts else "没有空间")
    ctx.metrics = {
        "headline": {"metric": f"已知最好策略相对调参 Continuum 的提升(%)，rate={best_rate}，每次 {n_tasks or len(evolve)} 个任务",
                     "value": top["known_gap_pct"], "baseline": "continuum_tuned",
                     "baseline_value": top["jct"]["continuum_tuned"], "delta_pct": -top["known_gap_pct"],
                     "verdict": f"{overall}（" + "，".join(f"{v}{verdicts.count(v)}档" for v in dict.fromkeys(verdicts)) + "）"},
        "per_rate": per_rate, "arrival_seeds": seeds, "n_tasks": n_tasks or len(evolve),
    }
    summary = [
        f"# P0 提升空间检查 — {ctx.run_id}", "",
        f"标定：`{ctx.calib.name}`" + ("（占位值，未经真机测量）" if ctx.calib.placeholder else "")
        + f"；trace：evolve 集 {len(evolve)} 个任务，每次模拟 {n_tasks or len(evolve)} 个；每档 {len(seeds)} 个到达种子。", "",
        f"**总判定：{ctx.metrics['headline']['verdict']}**", "",
        "平均任务完成时间（秒），越低越好：", "",
        _table(["到达率"] + names + ["已知提升%", "理论上限%", "随机策略分散度%", "显存峰值%", "判定"], rows), "",
        "- 已知提升：已知最好的策略（理想策略、随机策略中最好的有效者）比调参 Continuum 低多少。",
        "  理想策略知道工具真实耗时，但规则仍是人写的启发式，不是数学最优，所以这是下限。",
        "- 理论上限：调参 Continuum 下排队等待加缓存重算占完成时间的比例；工具耗时和 decode 时间策略省不掉。",
        "- 分散度：随机合法策略的（最大-最小）/中位数；大不代表有提升空间，要看有没有落在调参 Continuum 之下的。",
        "- 判定：已知提升 ≥5% 为“有空间”；已知提升不到但理论上限 ≥5% 为“不确定”；否则“没有空间”。", "",
        "随机策略里有效且胜过调参 Continuum 的个数：" + "，".join(
            f"rate {r}: {i['random']['n_beating_tuned']}/{i['random']['n']}" for r, i in per_rate.items()),
    ]
    ctx.save_text("summary.md", "\n".join(summary) + "\n")
    ctx.save_text("best_policy.py", render_with_params(
        (BASELINE_DIR / "continuum.py").read_text(encoding="utf-8"), top["tuned_params"]))
