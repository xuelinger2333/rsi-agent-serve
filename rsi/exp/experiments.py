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
    """预先检查：这个场景有没有可进化的空间（Q1）。逐档到达率分别测量。"""
    cfg, seeds = ctx.cfg, _seeds(ctx)
    evolve = ctx.traces("evolve")
    tools = sorted(tool_stats(evolve))
    fitted = fit_continuum(evolve)
    names = ["vllm_default", "fixed_ttl", "continuum", "continuum_tuned", "autellix", "oracle"]
    per_rate, rows = {}, []
    for rate in cfg["rates"]:
        spec = EvalSpec(evolve, ctx.calib, [rate], seeds)
        ospec = EvalSpec(evolve, ctx.calib, [rate], seeds, oracle=True)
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
        tuned = res["continuum_tuned"]["jct_mean"]
        best_known = min(r["jct_mean"] for r in res.values())
        d = res["continuum_tuned"]["per_rate"][str(rate)]
        info = {
            "jct": {n: res[n]["jct_mean"] for n in names},
            "valid": {n: res[n]["valid"] for n in names},
            "oracle_gap_pct": 100.0 * (tuned - res["oracle"]["jct_mean"]) / tuned,
            "best_known_gap_pct": 100.0 * (tuned - best_known) / tuned,
            "random": {"n": len(rj), "n_valid": sum(r["valid"] for r in rand), "min": rj[0],
                       "median": statistics.median(rj), "max": rj[-1],
                       "spread_pct": 100.0 * (rj[-1] - rj[0]) / statistics.median(rj),
                       "n_beating_tuned": sum(j < tuned for j in rj)},
            "tuned_diag": {k: d[k] for k in ("wait_share", "recompute_time_share", "tool_time_share",
                                              "cache_hit_rate", "mem_util", "jct_p99")},
            "tuned_params": tuned_params, "oracle_params": oracle_params,
        }
        per_rate[str(rate)] = info
        rows.append([rate] + [info["jct"][n] for n in names] + [info["oracle_gap_pct"],
                    info["random"]["spread_pct"], 100 * d["wait_share"], 100 * d["recompute_time_share"],
                    100 * d["mem_util"]])
        ctx.log(f"rate={rate}: tuned={tuned:.1f}s oracle_gap={info['oracle_gap_pct']:.1f}% "
                f"random_spread={info['random']['spread_pct']:.1f}%")
    usable = [r for r, i in per_rate.items() if i["oracle_gap_pct"] >= 5 or i["random"]["spread_pct"] >= 5]
    gaps = [i["oracle_gap_pct"] for i in per_rate.values()]
    best_rate = max(per_rate, key=lambda r: per_rate[r]["oracle_gap_pct"])
    ctx.metrics = {
        "headline": {"metric": "理想策略相对调参 Continuum 的最大提升(%)", "value": max(gaps),
                     "baseline": "continuum_tuned", "baseline_value": per_rate[best_rate]["jct"]["continuum_tuned"],
                     "delta_pct": -max(gaps),
                     "verdict": f"{len(usable)}/{len(per_rate)} 档有空间" if usable else "各档都没有空间"},
        "per_rate": per_rate, "rates_with_headroom": usable, "arrival_seeds": seeds,
    }
    summary = [
        f"# P0 提升空间检查 — {ctx.run_id}", "",
        f"标定：`{ctx.calib.name}`" + ("（占位值，未经真机测量）" if ctx.calib.placeholder else ""),
        f"；trace：evolve 集 {len(evolve)} 个任务；每档 {len(seeds)} 个到达种子。", "",
        "平均任务完成时间（秒），越低越好：", "",
        _table(["到达率"] + names + ["理想策略提升%", "随机策略分散度%", "排队占比%", "重算占比%", "显存利用%"], rows), "",
        "- 理想策略提升：理想策略比调参 Continuum 低多少。它知道工具真实耗时，但规则仍是人写的启发式，不是数学最优。",
        "- 随机策略分散度：随机合法策略的（最大-最小）/中位数。很小说明搜索面是平的。",
        "- 排队占比、重算占比：调参 Continuum 下，排队等待和缓存重算占任务完成时间的比例，是策略能影响的部分。", "",
        f"**有空间的到达率（理想策略提升或分散度 ≥5%）：{', '.join(usable) or '无'}**", "",
        "随机策略里胜过调参 Continuum 的个数：" + "，".join(
            f"rate {r}: {i['random']['n_beating_tuned']}/{i['random']['n']}" for r, i in per_rate.items()),
    ]
    ctx.save_text("summary.md", "\n".join(summary) + "\n")
    best_tuned = per_rate[best_rate]["tuned_params"]
    ctx.save_text("best_policy.py", render_with_params(
        (BASELINE_DIR / "continuum.py").read_text(encoding="utf-8"), best_tuned))
