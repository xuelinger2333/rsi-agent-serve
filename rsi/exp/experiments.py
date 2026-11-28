"""各实验的实现。每个函数拿到 RunContext，写 ctx.metrics（含 headline）和 summary.md。"""
from __future__ import annotations

import csv
import io
import random
import statistics

from rsi.baselines.build import baseline, fit_continuum, sample_parametric, tune_continuum, tune_oracle
from rsi.eval.scoring import EvalSpec, evaluate
from rsi.paths import resolve as resolve_path
from rsi.exp.runner import RunContext, experiment
from rsi.paths import BASELINE_DIR, RESULTS_DIR as ROOT_RESULTS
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


@experiment("A_real")
@experiment("A_offline")
def a_offline(ctx: RunContext) -> None:
    """阶段 A：离线进化是否优于调参，收益来自哪里（Q2、Q3、Q6）。

    各方案在 evolve 集上用相同的评估次数预算搜索，选出的策略在 select 集上比较。
      continuum         离线拟合的 Continuum（参考线，也是进化的起点）
      continuum_tuned   对 Continuum 参数做贝叶斯优化
      random_search     从参数化策略族随机抽
      oneshot           大模型写一版，不迭代
      best_of_n         大模型独立写 N 版取最好（N = 预算）
      evolve            OpenEvolve 迭代进化（整份重写，MAP-Elites + 岛模型）
      greedy            永远从当前最好出发、每次只改几行、变好才接受的朴素迭代
      greedy_tuned      同上，但起点是调参后的 Continuum（先调参、再改结构）
    后三个需要大模型；没有配置 API 时跳过并在结论里注明。
    """
    import gzip
    import json
    import os
    import shutil

    from rsi.evolve import llm
    from rsi.evolve import search
    from rsi.evolve.evaluator import context, score_source
    from rsi.evolve.prompt import system_prompt
    from rsi.paths import resolve

    cfg, budget = ctx.cfg, ctx.cfg["budget"]
    evolve, select = ctx.traces("evolve"), ctx.traces("select")
    tstats = tool_stats(evolve)
    fitted = fit_continuum(evolve)
    seeds = _seeds(ctx)
    arch = ctx.dir / "archive"
    arch.mkdir(exist_ok=True)
    evals_log, llm_log = arch / "evals.jsonl", arch / "llm_io.jsonl"

    # 续跑：把上次的日志解压回来，已经跑完的方案直接从日志恢复，没跑完的清掉重跑
    prior: dict = {}
    if ctx.resumed:
        for p in (evals_log, llm_log):
            gz = p.with_name(p.name + ".gz")
            if gz.exists() and not p.exists():
                with gzip.open(gz, "rb") as src_f, open(p, "wb") as dst:
                    shutil.copyfileobj(src_f, dst)
                gz.unlink()
        if evals_log.exists():
            with open(evals_log, encoding="utf-8") as f:
                for line in f:
                    r = json.loads(line)
                    prior.setdefault(r["arm"], []).append(r)
    llm_err_before = {t: v["errors"] for t, v in llm.usage_summary(llm_log)["by_tag"].items()}

    def restored(arm: str, need: int, final: str | None = None):
        recs = prior.get(arm, [])
        if final and prior.get(final):
            return {"best_source": prior[final][-1]["source"], "best": prior[final][-1], "n_evals": len(recs)}
        if not final and recs and len(recs) + llm_err_before.get(arm, 0) >= need:
            return search._pick([(r["source"], r) for r in recs])
        if recs:        # 半截的记录：清掉，免得和重跑的混在一起
            ctx.log(f"{arm}: dropping {len(recs)} partial records")
            keep = [l for l in open(evals_log, encoding="utf-8") if json.loads(l)["arm"] != arm]
            evals_log.write_text("".join(keep), encoding="utf-8", newline="\n")
        return None
    ectx = {"traces": str(resolve(cfg["traces"]["evolve"])), "calibration": str(resolve(cfg["calibration"])),
            "rates": cfg["rates"], "seeds": seeds, "n_tasks": cfg.get("n_tasks"), "stats_enabled": False,
            "ref_params": fitted, "evals_log": str(evals_log)}
    ctx.save_json("archive/eval_context.json", ectx)
    os.environ["RSI_EVAL_CONTEXT"] = str(arch / "eval_context.json")
    os.environ["RSI_LLM_LOG"] = str(llm_log)
    if cfg.get("llm_budget_cny"):
        os.environ["RSI_LLM_BUDGET_CNY"] = str(cfg["llm_budget_cny"])

    # 复用旧运行里大模型已经写好的候选：独立生成的方案不依赖评分规则，换规则后重新评分即可，不必再花钱生成
    reuse_id, reused = (cfg.get("reuse_samples_from") or {}).get(ctx.seed), {}
    if reuse_id and not ctx.resumed:
        reuse_exp = cfg.get("reuse_samples_exp") or ctx.exp_id
        old_dir = ROOT_RESULTS / reuse_exp / "runs" / reuse_id
        old_m = json.loads((old_dir / "manifest.json").read_text(encoding="utf-8"))
        assert old_m["seed"] == ctx.seed and old_m["exp_id"] == reuse_exp, "只能复用同一种子的候选"
        with gzip.open(old_dir / "archive" / "evals.jsonl.gz", "rt", encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if r["arm"] in ("oneshot", "best_of_n"):
                    reused.setdefault(r["arm"], []).append(r["source"])
        ctx.manifest["reused_samples_from"] = reuse_id
        ctx._write_manifest()

    def rescore(arm: str):
        ctx.log(f"{arm}: re-scoring {len(reused[arm])} candidates from {reuse_id}")
        return search._pick([(src, score_source(src, arm=arm, extra={"i": i, "reused": True}))
                             for i, src in enumerate(reused[arm])])
    st = context()
    spec_e, ref_e = st["spec"], st["ref"]
    # select 集：换任务，也换到达种子
    spec_s = EvalSpec(select, ctx.calib, cfg["rates"], [s + 500 for s in seeds], n_tasks=cfg.get("n_tasks"))
    ref_s = evaluate(baseline("continuum", fitted), spec_s)

    cont_src = render_with_params((BASELINE_DIR / "continuum.py").read_text(encoding="utf-8"), fitted)
    ref_rec = score_source(cont_src, arm="continuum", log=not prior.get("continuum"))
    arms: dict = {"continuum": {"best_source": cont_src, "best": ref_rec, "n_evals": 1}}
    skipped: dict = {}

    arms["continuum_tuned"] = restored("continuum_tuned", budget, final="continuum_tuned_final")
    if not arms["continuum_tuned"]:
        ctx.log(f"continuum_tuned: {budget} trials")
        params, _, hist = tune_continuum(evolve, spec_e, ref_e, budget, ctx.seed)
        src = render_with_params((BASELINE_DIR / "continuum.py").read_text(encoding="utf-8"), params)
        with open(evals_log, "a", encoding="utf-8") as f:       # 调参的逐次记录并入同一份日志
            for h in hist:
                f.write(json.dumps({"arm": "continuum_tuned", "valid": h["valid"], "jct_mean": h["jct_mean"],
                                    "params": h["params"]}, ensure_ascii=False) + "\n")
        arms["continuum_tuned"] = {"best_source": src, "best": score_source(src, arm="continuum_tuned_final"), "n_evals": budget}

    arms["random_search"] = restored("random_search", budget)
    if not arms["random_search"]:
        ctx.log(f"random_search: {budget} samples")
        arms["random_search"] = search.random_search(sorted(tstats), budget, ctx.seed)

    if llm.available():
        system = system_prompt(ctx.calib, tstats, stats_enabled=False)
        ctx.save_text("archive/system_prompt.txt", system)
        want = cfg.get("llm_arms") or ["oneshot", "best_of_n", "evolve", "greedy"]     # 只跑其中几个方案以省钱
        if "oneshot" in want:
            arms["oneshot"] = restored("oneshot", 1) or (rescore("oneshot") if reused.get("oneshot") else None)
        if "oneshot" in want and not arms["oneshot"]:
            ctx.log("oneshot")
            arms["oneshot"] = search.llm_samples(system, cont_src, ref_rec["feedback"], 1, "oneshot", cfg["temperature"])
        if "best_of_n" in want:
            arms["best_of_n"] = restored("best_of_n", budget) or (rescore("best_of_n") if reused.get("best_of_n") else None)
        if "best_of_n" in want and not arms["best_of_n"]:
            ctx.log(f"best_of_n: {budget} samples")
            arms["best_of_n"] = search.llm_samples(system, cont_src, ref_rec["feedback"], budget, "best_of_n", cfg["temperature"])
        if "evolve" in want:
            arms["evolve"] = restored("evolve", budget, final="evolve_final")
        if "evolve" in want and not arms["evolve"]:
            ctx.log(f"evolve: {budget} iterations")
            arms["evolve"] = search.openevolve_search(system, cont_src, budget, ctx.seed, arch,
                                                      temperature=cfg["temperature"], parallel=cfg.get("parallel", 4))
        if "greedy" in want:
            arms["greedy"] = restored("greedy", budget)
            if not arms["greedy"]:
                ctx.log(f"greedy: {budget} small-step iterations")
                arms["greedy"] = search.greedy_search(system, cont_src, ref_rec, budget, cfg["temperature"],
                                                      parallel=cfg.get("parallel", 4))
        if "greedy_tuned" in want:      # 同样的小步迭代，但从调参后的 Continuum 出发，而不是从离线拟合的出发
            arms["greedy_tuned"] = restored("greedy_tuned", budget)
            if not arms["greedy_tuned"]:
                ctx.log(f"greedy_tuned: {budget} small-step iterations from the tuned policy")
                t = arms["continuum_tuned"]
                arms["greedy_tuned"] = search.greedy_search(system, t["best_source"], t["best"], budget, cfg["temperature"],
                                                            parallel=cfg.get("parallel", 4), arm="greedy_tuned")
    else:
        for a in ("oneshot", "best_of_n", "evolve", "greedy"):
            skipped[a] = "没有配置大模型 API（.env 里的 RSI_LLM_API_KEY）"
        ctx.log("LLM arms skipped: no API configured")

    # 学习曲线：各方案到第 k 次评估为止的最好有效成绩
    curve, counts = io.StringIO(), {}
    w = csv.writer(curve, lineterminator="\n")
    w.writerow(["arm", "eval", "valid", "jct_mean", "best_so_far"])
    with open(evals_log, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            a = r["arm"]
            if a.endswith("_final") or a == "continuum":
                continue
            c = counts.setdefault(a, {"n": 0, "invalid": 0, "best": None, "reasons": {}})
            c["n"] += 1
            if r["valid"]:
                c["best"] = r["jct_mean"] if c["best"] is None else min(c["best"], r["jct_mean"])
            else:
                c["invalid"] += 1
                for reason in r.get("reasons") or ["invalid"]:
                    key = reason.split(": ")[-2 if reason.startswith("rate=") else 0].split(":")[0]
                    c["reasons"][key] = c["reasons"].get(key, 0) + 1
            w.writerow([a, c["n"], int(r["valid"]), r["jct_mean"], c["best"]])
    ctx.save_text("curve.csv", curve.getvalue())

    # 别处得到的策略文件（例如在另一份标定下进化出来的）：不参与搜索，只在同一张表里比较
    for name, path in (cfg.get("extra_policies") or {}).items():
        src = resolve(path).read_text(encoding="utf-8")
        arms[name] = {"best_source": src, "best": score_source(src, arm=f"extra_{name}", log=False), "n_evals": 0}

    # 在 select 集上比较
    table, rows = {}, []
    for name, a in arms.items():
        row = {"n_evals": counts.get(name, {}).get("n", a["n_evals"]), "found_valid": a["best_source"] is not None}
        if a["best_source"]:
            ctx.save_text(f"policies/{name}.py", a["best_source"])
            from rsi.policies.loader import load_source
            rs = evaluate(load_source(a["best_source"]), spec_s, ref_s)
            row.update(evolve_jct=a["best"]["jct_mean"], evolve_vs_ref_pct=100 * (a["best"]["jct_mean"] / ref_e["jct_mean"] - 1),
                       select_jct=rs["jct_mean"], select_valid=rs["valid"],
                       select_vs_ref_pct=100 * (rs["jct_mean"] / ref_s["jct_mean"] - 1),
                       select_reasons=rs["reasons"][:3], lines=len(a["best_source"].splitlines()))
        c = counts.get(name, {})
        row.update(invalid=c.get("invalid", 0), invalid_reasons=c.get("reasons", {}))
        table[name] = row
    tuned = table["continuum_tuned"]
    for name, row in table.items():
        if row["found_valid"]:
            row["select_vs_tuned_pct"] = 100 * (row["select_jct"] / tuned["select_jct"] - 1)
            rows.append([name, row["n_evals"], row["invalid"], row["evolve_jct"], row["evolve_vs_ref_pct"],
                         row["select_jct"], row["select_vs_ref_pct"], row["select_vs_tuned_pct"],
                         "是" if row["select_valid"] else "否", row["lines"]])
        else:
            rows.append([name, row["n_evals"], row["invalid"], "-", "-", "-", "-", "-", "没找到有效策略", "-"])
    usage = llm.usage_summary(llm_log)
    cost = usage.get("cost_cny") if usage["calls"] and not llm.is_fake() else None

    main = next((a for a in ("evolve", "greedy", "greedy_tuned") if table.get(a, {}).get("found_valid")), None)
    if main:
        d = table[main]["select_vs_tuned_pct"]
        verdict = (f"{main} " + ("胜过调参" if d <= -5 else "略好于调参" if d < 0 else "没有胜过调参")
                   + f"（{d:+.1f}%，select 集，单个种子）")
        head = {"metric": f"{main} 策略在 select 集上的平均完成时间(秒)", "value": table[main]["select_jct"],
                "baseline": "continuum_tuned", "baseline_value": tuned["select_jct"], "delta_pct": d, "verdict": verdict}
    else:
        best_name = min((n for n, r in table.items() if r["found_valid"]), key=lambda n: table[n]["select_jct"])
        head = {"metric": f"不含大模型的最好方案（{best_name}）在 select 集上的平均完成时间(秒)",
                "value": table[best_name]["select_jct"], "baseline": "continuum_tuned",
                "baseline_value": tuned["select_jct"], "delta_pct": table[best_name]["select_vs_tuned_pct"],
                "verdict": "大模型方案未运行" if skipped else "进化没有找到有效策略"}
    if llm.is_fake():
        head["verdict"] = "假模型，仅验证流程"
    failed = {t: v["errors"] for t, v in usage["by_tag"].items() if v.get("errors")}
    if failed:          # 例如余额耗尽：该方案没有用满预算，不能和其他方案比
        head["verdict"] = ("不完整，不能作为结论（大模型调用失败：" + "，".join(f"{t} {n} 次" for t, n in failed.items())
                           + f"）；仅供参考：{head['verdict']}")
        ctx.status = "incomplete"
    ctx.metrics = {"headline": head, "arms": table, "skipped": skipped, "budget": budget, "llm": usage,
                   "llm_cost": cost, "llm_model": "fake" if llm.is_fake() else llm.settings()["model"],
                   "ref": {"evolve_jct": ref_e["jct_mean"], "select_jct": ref_s["jct_mean"]}}
    summary = [
        f"# A 离线进化 — {ctx.run_id}", "",
        f"标定：`{ctx.calib.name}`" + ("（占位值，未经真机测量）" if ctx.calib.placeholder else "")
        + f"；到达率 {cfg['rates']}；每次模拟 {cfg.get('n_tasks') or len(evolve)} 个任务；每个方案的评估预算 {budget} 次；"
        + f"大模型：{ctx.metrics['llm_model']}。", "",
        f"**结论：{head['verdict']}**", "",
        _table(["方案", "评估次数", "无效候选", "evolve 完成时间", "对参考%", "select 完成时间", "对参考%", "对调参%", "select 有效", "行数"], rows), "",
        "- “对参考”是相对离线拟合的 Continuum，“对调参”是相对贝叶斯调参后的 Continuum；负数表示更快。",
        "- evolve 列是搜索时看到的成绩，select 列换了任务和到达种子；两者的落差就是过拟合的程度。",
        "- 无效候选的原因分布、每次评估的源码在 `archive/evals.jsonl`；学习曲线在 `curve.csv`。", "",
    ]
    if skipped:
        summary += ["未运行的方案：" + "；".join(f"{k}（{v}）" for k, v in skipped.items()), ""]
    if usage["calls"]:
        summary += [f"大模型调用 {usage['calls']} 次（失败 {usage['errors']} 次），输入 {usage['prompt_tokens']} token，"
                    f"输出 {usage['completion_tokens']} token" + (f"，其中命中缓存 {usage.get('prompt_cache_hit_tokens', 0)}，思考 token {usage.get('reasoning_tokens', 0)}；"
                       f"按 .env 里的单价估算约 {cost:.2f} 元。" if cost is not None else "。"), ""]
    if reuse_id:
        summary += [f"oneshot 和 best_of_n 的候选沿用自 `{cfg.get('reuse_samples_exp') or ctx.exp_id}/{reuse_id}`（同一模型当时生成），本次只重新评分，没有重新调用大模型。", ""]
    if cfg.get("extra_policies"):
        summary += ["表中 " + "、".join(cfg["extra_policies"]) + " 是别处得到的策略文件，不参与本次搜索，评估次数记为 0。", ""]
    ctx.save_text("summary.md", "\n".join(summary) + "\n")
    if main:
        shutil.copyfile(ctx.dir / "policies" / f"{main}.py", ctx.dir / "best_policy.py")
    for p in (evals_log, llm_log):            # 日志压缩后保留
        if p.exists():
            with open(p, "rb") as src_f, gzip.open(str(p) + ".gz", "wb") as dst:
                shutil.copyfileobj(src_f, dst)
            p.unlink()


def _drift_workload(a_tasks, b_tasks, n, rate, seed, switch_at=None, burst=None):
    """前半段取 a_tasks；switch_at 之后改取 b_tasks；burst=(起始序号, 新到达率)。返回 (workload, 漂移时刻)。"""
    rng = random.Random(f"drift-{seed}")
    a, b = list(a_tasks), list(b_tasks or a_tasks)
    rng.shuffle(a)
    rng.shuffle(b)
    t, out, t_half = 0.0, [], None
    for i in range(n):
        r = burst[1] if burst and i >= burst[0] else rate
        t += rng.expovariate(r)
        if i == n // 2:
            t_half = t
        src = b if switch_at is not None and i >= switch_at else a
        task = src[i % len(src)]
        out.append((t, {**task, "task_id": f"{task['task_id']}#{i}"}))
    return out, t_half


@experiment("B_stats")
def b_stats(ctx: RunContext) -> None:
    """阶段 B：负载漂移时，能读写 stats 的在线自适应是否有用（Q4）。

    每个场景在任务序列的中点发生漂移，比较漂移之后到达的任务的平均完成时间。
      continuum          离线拟合、固定不变（阶段 A 那类策略的代表）
      continuum_online   人写的在线版本：每类工具的耗时分布在 stats 里实时更新
      oracle             知道工具真实耗时、按场景调过旋钮的参考线
    进化出的策略（A 的最优、B 的最优）在配置了大模型后加入对比。
    """
    from rsi.sim.engine import Simulator

    cfg = ctx.cfg
    evolve, drift = ctx.traces("evolve"), ctx.traces("drift")
    fitted = fit_continuum(evolve)
    n, rate, half = cfg["n_tasks"], cfg["rate"], cfg["n_tasks"] // 2
    seeds = _seeds(ctx)
    import itertools

    pols = {"continuum": [(baseline("continuum", fitted), False, False)],
            "continuum_online": [(baseline("continuum_online"), True, False)],
            # 理想策略的几个旋钮按场景网格搜索，取漂移后成绩最好的一组
            "oracle": [(baseline("oracle", {"max_hold": h, "prio_mode": pm, "protect_on_arrival": poa}), False, True)
                       for h, pm, poa in itertools.product(cfg["oracle_holds"], ["prog_fcfs", "las"], [True, False])]}
    from rsi.policies.loader import load_policy
    extra = cfg.get("extra_policies") or {}          # 名字 -> 策略文件：阶段 A 得到的静态策略，不读写 stats
    for name, path in extra.items():
        pols[name] = [(load_policy(resolve_path(path)), False, False)]
    scenarios = ["no_drift", "tool_slow", "workload_switch", "burst"]
    res: dict = {}
    for sc in scenarios:
        res[sc] = {}
        for name, variants in pols.items():
            best = None
            for lp, stats_on, oracle in variants:
                pre, post = [], []
                for seed in seeds:
                    wl, t_half = _drift_workload(evolve, drift, n, rate, seed,
                                                 switch_at=half if sc == "workload_switch" else None,
                                                 burst=(half, cfg["burst_rate"]) if sc == "burst" else None)
                    scale = tuple((t_half, t, cfg["slow_factor"]) for t in cfg["slow_tools"]) if sc == "tool_slow" else ()
                    sim = Simulator(wl, ctx.calib, lp.new(), stats_enabled=stats_on, oracle=oracle, tool_scale=scale)
                    sim.run()
                    pre += [j for _, arr, j, _ in sim.task_records if arr < t_half]
                    post += [j for _, arr, j, _ in sim.task_records if arr >= t_half]
                r = {"pre_jct": sum(pre) / len(pre), "post_jct": sum(post) / len(post)}
                if best is None or r["post_jct"] < best["post_jct"]:
                    best = r
            res[sc][name] = best
        ctx.log(f"{sc}: " + ", ".join(f"{k}={v['post_jct']:.1f}" for k, v in res[sc].items()))
    rows = []
    for sc in scenarios:
        c, o, orc = res[sc]["continuum"], res[sc]["continuum_online"], res[sc]["oracle"]
        res[sc]["online_vs_static_pct"] = 100 * (o["post_jct"] / c["post_jct"] - 1)
        res[sc]["oracle_vs_static_pct"] = 100 * (orc["post_jct"] / c["post_jct"] - 1)
        for name in extra:
            res[sc][f"{name}_vs_static_pct"] = 100 * (res[sc][name]["post_jct"] / c["post_jct"] - 1)
        rows.append([sc, c["pre_jct"], c["post_jct"], o["post_jct"], orc["post_jct"],
                     res[sc]["online_vs_static_pct"], res[sc]["oracle_vs_static_pct"]]
                    + [res[sc][f"{name}_vs_static_pct"] for name in extra])
    d = res["tool_slow"]["online_vs_static_pct"]
    helped = [sc for sc in scenarios[1:] if res[sc]["online_vs_static_pct"] <= -5]
    ctx.metrics = {
        "headline": {"metric": "工具变慢后，在线版本的漂移后完成时间(秒)", "value": res["tool_slow"]["continuum_online"]["post_jct"],
                     "baseline": "continuum（固定）", "baseline_value": res["tool_slow"]["continuum"]["post_jct"],
                     "delta_pct": d,
                     "verdict": f"在线统计在 {len(helped)}/3 个漂移场景里改善 ≥5%" + (f"（{'、'.join(helped)}）" if helped else "") + ("" if extra else "；仅人写策略")},
        "scenarios": res, "arrival_seeds": seeds,
    }
    ctx.save_text("summary.md", "\n".join([
        f"# B 在线统计量 — {ctx.run_id}", "",
        f"标定：`{ctx.calib.name}`" + ("（占位值，未经真机测量）" if ctx.calib.placeholder else "")
        + f"；每次模拟 {n} 个任务，到达率 {rate}/s，漂移发生在第 {half} 个任务到达时；{len(seeds)} 个到达种子。", "",
        f"**结论：{ctx.metrics['headline']['verdict']}**", "",
        "平均任务完成时间（秒）：", "",
        _table(["场景", "固定策略·漂移前", "固定策略·漂移后", "在线版本·漂移后", "理想策略·漂移后", "在线对固定%", "理想对固定%"] + [f"{n}对固定%" for n in extra], rows), "",
        f"- tool_slow：{cfg['slow_tools']} 的耗时乘以 {cfg['slow_factor']}；workload_switch：后半段换成 drift 集的函数调用任务；"
        f"burst：到达率从 {rate} 跳到 {cfg['burst_rate']}。",
        "- 理想策略知道工具真实耗时，旋钮按场景网格搜索后取最好的一组；它的规则是人写的启发式，只是知情参考线，不是上限。",
        ("- 额外策略：" + "；".join(f"`{k}` = `{v}`" for k, v in extra.items()) + "。它们是阶段 A 得到的静态策略，不使用在线统计。"
         if extra else "- 这次只比较了人写的策略。"),
    ]) + "\n")


@experiment("D_meta")
def d_meta(ctx: RunContext) -> None:
    """阶段 D（最小版）：把一次失败的搜索的原始记录交给大模型，看它能不能自己诊断并提出改搜索方式（Q5）。

    材料取自评分规则版本 1 下的一次 A_offline 运行：搜索设置的文字描述、各方案的结果、无效原因分布、
    完成时间分布、参考策略和几个随机候选的评估反馈。不给任何人工分析的结论。
    模型独立回答 n_samples 次。是否提出了后来实际起作用的三项修改，由人读回复后判定，写在实验目录的 README 里。
    """
    import glob
    import gzip
    import json
    import os

    from rsi.evolve import llm
    from rsi.evolve.evaluator import context, feedback_text
    from rsi.eval.scoring import evaluate as score
    from rsi.policies.loader import load_source

    cfg = ctx.cfg
    src_dir = ctx.dir.parents[2] / "A_offline" / "runs" / cfg["source_run"]
    if ctx.smoke:
        src_dir = ROOT_RESULTS / "A_offline" / "runs" / cfg["source_run"]
    rows = [json.loads(l) for l in gzip.open(src_dir / "archive" / "evals.jsonl.gz", "rt", encoding="utf-8")]
    ref_jct = next(r for r in rows if r["arm"] == "continuum")["jct_mean"]
    system_inner = (src_dir / "archive" / "system_prompt.txt").read_text(encoding="utf-8")
    os.environ["RSI_EVAL_CONTEXT"] = str(src_dir / "archive" / "eval_context.json")
    os.environ["RSI_LLM_LOG"] = str(ctx.dir / "llm_io.jsonl")
    os.environ["RSI_LLM_BUDGET_CNY"] = str(cfg.get("llm_budget_cny", 0.5))
    st = context()

    lines = ["| arm | candidates | ran | valid | best valid JCT vs reference | raw JCT / reference (all that ran): min, p10, median, p90 | invalid reasons (count of candidates) |", "|---|---|---|---|---|---|---|"]
    for arm in ("continuum_tuned", "random_search", "best_of_n", "evolve"):
        ev = [r for r in rows if r["arm"] == arm]
        ran = sorted(r["jct_mean"] / ref_jct for r in ev if r.get("jct_mean"))
        valid = [r["jct_mean"] / ref_jct for r in ev if r["valid"]]
        q = lambda p: ran[int(p * (len(ran) - 1))]      # noqa: E731
        reasons: dict = {}
        for r in ev:
            kinds = {x.split(": ")[-2 if x.startswith("rate=") else 0].split(":")[0] for x in (r.get("reasons") or [])}
            for k in kinds:
                reasons[k] = reasons.get(k, 0) + 1
        lines.append(f"| {arm} | {len(ev)} | {len(ran)} | {len(valid)} | "
                     + (f"{100 * (min(valid) - 1):+.1f}%" if valid else "none valid")
                     + f" | {ran[0]:.2f}, {q(.1):.2f}, {q(.5):.2f}, {q(.9):.2f} | "
                     + (", ".join(f"{k}={v}" for k, v in sorted(reasons.items(), key=lambda kv: -kv[1])) or "(not recorded)") + " |")
    table = "\n".join(lines)

    rng = random.Random(f"meta-{ctx.seed}")
    pool = [r for r in rows if r["arm"] in ("best_of_n", "evolve") and r.get("jct_mean") and not r["valid"]]
    samples = []
    for r in rng.sample(pool, cfg["n_candidate_examples"]):
        res = score(load_source(r["source"]), st["spec"], st["ref"])
        fb = "\n".join(l for l in feedback_text(res, st["ref"]).splitlines() if not l.startswith("INVALID"))
        samples.append(f"Candidate from `{r['arm']}` (verdict under the rules in force: INVALID, score 0; reasons: "
                       + "; ".join((r.get("reasons") or [])[:3]) + f")\n```python\n{r['source']}```\nDiagnostics:\n{fb}")
    ref_fb = feedback_text(st["ref"], st["ref"])

    packet = f"""You are reviewing an automated search that tried, and failed, to improve a scheduling policy with an LLM.
Your job is NOT to write a better policy. Your job is to work out why the SEARCH PROCEDURE failed and how to change the
search procedure and/or the evaluation so that it can succeed.

## What the inner LLM was told (its system prompt, verbatim)
<<<
{system_inner}
>>>

## How the search was run
- Reference policy: the Continuum-style policy shown to the inner LLM (per-tool ttl fitted offline, FCFS by task).
- Scoring rules in force: a candidate is INVALID and gets score 0 if, in ANY single simulation run (3 arrival rates x 2 random
  seeds, 240 tasks each), its p99 completion time exceeds 1.2x the reference's p99 for that run, or the longest queue wait
  exceeds 20 x max(mean queue wait, 1 second). Valid candidates get score = reference mean JCT / candidate mean JCT.
- Arms, 100 evaluations each:
  - continuum_tuned: Bayesian optimisation (TPE) of 5 numeric parameters of the reference policy.
  - random_search: random samples from a hand-written parametric policy family.
  - best_of_n: the inner LLM writes 100 independent complete policies from the reference policy plus its feedback.
  - evolve: OpenEvolve, 100 iterations. Each iteration picks a parent program from a MAP-Elites archive with 3 islands
    (70% from the archive, 20% from the current island, 10% random), shows the LLM the parent, its feedback and the top
    programs, and asks for a complete rewrite of the file. Programs are ranked by score.

## Results (JCT = mean job completion time; lower is better; 1.00 = reference)
{table}

After 100 iterations the evolve arm returned a policy equal to the reference to within 1%.

## Feedback text the reference policy received
{ref_fb}

## {cfg['n_candidate_examples']} randomly chosen LLM-written candidates with their diagnostics
{chr(10).join(samples)}

## Your answer
1. Diagnosis: the most important reasons the search failed, ranked, each tied to specific numbers above.
2. Proposed changes: up to 5 concrete changes to the search procedure or the evaluation rules (not to the policy), ranked by
   expected impact. For each: what exactly to change, and what you expect to observe if you are right.
Be specific and brief (under 500 words in total)."""
    ctx.save_text("packet.md", packet)
    replies = []
    for i in range(cfg["n_samples"]):
        ctx.log(f"meta sample {i + 1}/{cfg['n_samples']}")
        replies.append(llm.chat([{"role": "user", "content": packet}], temperature=cfg["temperature"], tag="meta",
                                max_tokens=1500))
        ctx.save_text(f"replies/reply_{i + 1}.md", replies[-1])
    usage = llm.usage_summary(ctx.dir / "llm_io.jsonl")
    ctx.metrics = {"headline": {"metric": "元诊断回复数", "value": len(replies), "baseline": "", "baseline_value": None,
                                "delta_pct": None, "verdict": "回复待人工判定，见 results/D_meta/README.md"},
                   "source_run": cfg["source_run"], "llm": usage,
                   "llm_model": "fake" if llm.is_fake() else llm.settings()["model"]}
    ctx.save_text("summary.md", "\n".join([
        f"# D 元诊断 — {ctx.run_id}", "",
        f"材料来自 `{cfg['source_run']}`（评分规则版本 1 下失败的那次搜索），见 `packet.md`；模型 {ctx.metrics['llm_model']}，"
        f"独立回答 {len(replies)} 次，见 `replies/`。", "",
        f"大模型调用 {usage['calls']} 次，输入 {usage['prompt_tokens']} token，输出 {usage['completion_tokens']} token，"
        f"估算约 {usage.get('cost_cny', 0):.2f} 元。", "",
        "判定（是否提出了后来实际起作用的修改）由人读回复后写在 `results/D_meta/README.md`。", ""]))


@experiment("C_online")
def c_online(ctx: RunContext) -> None:
    """阶段 C：在线进化。负载分成若干段（epoch），中途发生漂移；每段结束后可以用刚观察到的任务更新策略（Q4 Q6）。

    每段是一次独立的模拟（上一段的排队状态不带到下一段，这是简化）。在线方法的流程：
      1. 回滚检查：如果上一段换过策略，用本段观察到的任务回放比较新旧策略，旧的明显更好就退回去；
      2. 搜索：在本段任务的回放上找更好的策略；
      3. 影子验证：候选要在另一组到达种子的回放上比当前策略好 shadow_margin_pct 以上才上线。
    方法：
      static            离线拟合的 Continuum，从不更新
      static_*          配置里给的静态策略文件（阶段 A 的产物）
      refit             每段用最新任务重新拟合各工具的保留时间（不搜索）
      retune            每段做 k 次贝叶斯调参（不花钱的对照）
      llm_greedy        每段做 k 次大模型小步迭代
    """
    import json
    import os

    from rsi.evolve import llm, search
    from rsi.evolve.evaluator import feedback_text
    from rsi.evolve.prompt import system_prompt
    from rsi.policies.loader import PolicyViolation, load_policy, load_source
    from rsi.traces.io import make_workload

    cfg = ctx.cfg
    evolve, drift_pool = ctx.traces("evolve"), ctx.traces("drift")
    N, E, D, k = cfg["n_tasks"], cfg["epochs"], cfg["drift_epoch"], cfg["k_per_epoch"]
    margin = 1 - cfg["shadow_margin_pct"] / 100
    base_src = (BASELINE_DIR / "continuum.py").read_text(encoding="utf-8")
    src_of = lambda params: render_with_params(base_src, params)      # noqa: E731
    static_src = src_of(fit_continuum(evolve))
    statics = {"static": static_src}
    for name, path in (cfg.get("static_policies") or {}).items():
        statics[f"static_{name}"] = resolve_path(path).read_text(encoding="utf-8")
    online = ["refit", "retune"] + (["llm_greedy"] if llm.available() else [])
    evals_log = ctx.dir / "evals.jsonl"
    os.environ["RSI_LLM_LOG"] = str(ctx.dir / "llm_io.jsonl")
    if cfg.get("llm_budget_cny"):
        os.environ["RSI_LLM_BUDGET_CNY"] = str(cfg["llm_budget_cny"])

    def jct(src: str, spec: EvalSpec, ref: dict | None):
        try:
            return evaluate(load_source(src), spec, ref)
        except PolicyViolation as e:
            return {"valid": False, "jct_mean": None, "reasons": e.reasons, "per_rate": {}}

    res: dict = {}
    for sc, sc_cfg in cfg["scenarios"].items():
        cur = {m: static_src for m in online}
        prev = {m: None for m in online}
        stat = {m: {"deploys": 0, "rollbacks": 0, "rejected": 0} for m in online}
        realized: dict = {m: [] for m in list(statics) + online}
        for e in range(E):
            after = e >= D
            pool = drift_pool if (after and sc_cfg.get("switch_pool")) else evolve
            rate = sc_cfg["rate_after"] if after else sc_cfg["rate_before"]
            wl = make_workload(pool, rate, 100000 * ctx.seed + 100 * e + 1, N)
            actual = EvalSpec(pool, ctx.calib, [rate], [0], n_tasks=N)
            actual._workloads[(rate, 0)] = wl
            ref_actual = evaluate(load_source(static_src), actual)
            for m, src in {**statics, **cur}.items():
                r = ref_actual if m == "static" else jct(src, actual, ref_actual)
                realized[m].append(r["jct_mean"])
            ctx.log(f"{sc} epoch {e}{' (drifted)' if after else ''}: "
                    + ", ".join(f"{m}={v[-1]:.0f}" if v[-1] else f"{m}=collapse" for m, v in realized.items()))
            if e == E - 1:
                break
            # 本段观察到的东西：任务和到达率。回放 = 同一批任务换到达时间重排
            seen = [t for _, t in wl]
            rate_obs = N / wl[-1][0]
            s0 = 100000 * ctx.seed + 100 * e
            search_spec = EvalSpec(seen, ctx.calib, [rate_obs], [s0 + 10, s0 + 11])
            shadow_spec = EvalSpec(seen, ctx.calib, [rate_obs], [s0 + 20, s0 + 21])
            ref_search, ref_shadow = evaluate(load_source(static_src), search_spec), evaluate(load_source(static_src), shadow_spec)
            for m in online:
                # 1. 回滚检查
                if prev[m] is not None:
                    a, b = jct(cur[m], shadow_spec, ref_shadow), jct(prev[m], shadow_spec, ref_shadow)
                    if b["valid"] and (not a["valid"] or b["jct_mean"] < a["jct_mean"] * margin):
                        cur[m], stat[m]["rollbacks"] = prev[m], stat[m]["rollbacks"] + 1
                prev[m] = None

                def score_fn(src, arm="", extra=None, _m=m):
                    r = jct(src, search_spec, ref_search)
                    with open(evals_log, "a", encoding="utf-8") as f:
                        f.write(json.dumps({"scenario": sc, "epoch": e, "method": _m, "valid": bool(r["valid"]),
                                            "jct_mean": r.get("jct_mean"), "reasons": r["reasons"], **(extra or {}),
                                            "source": src}, ensure_ascii=False) + "\n")
                    return {"valid": bool(r["valid"]), "jct_mean": r.get("jct_mean"), "reasons": r["reasons"],
                            "feedback": feedback_text(r, ref_search)}

                # 2. 搜索
                cand = None
                if m == "refit":
                    cand = src_of(fit_continuum(seen))
                elif m == "retune":
                    params, _, _ = tune_continuum(seen, search_spec, ref_search, k, 100 * ctx.seed + e)
                    cand = src_of(params)
                elif m == "llm_greedy":
                    init = score_fn(cur[m], extra={"i": -1, "change": "(current policy)"})
                    if init["valid"]:
                        out = search.greedy_search(system_prompt(ctx.calib, tool_stats(seen), False), cur[m], init, k,
                                                   cfg["temperature"], parallel=cfg.get("parallel", 4), score_fn=score_fn)
                        cand = out["best_source"]
                # 3. 影子验证
                if cand and cand != cur[m]:
                    a, b = jct(cur[m], shadow_spec, ref_shadow), jct(cand, shadow_spec, ref_shadow)
                    if b["valid"] and (not a["valid"] or b["jct_mean"] < a["jct_mean"] * margin):
                        prev[m], cur[m] = cur[m], cand
                        stat[m]["deploys"] += 1
                    else:
                        stat[m]["rejected"] += 1
        mean = lambda xs: (sum(xs) / len(xs)) if xs and all(x is not None for x in xs) else None      # noqa: E731
        res[sc] = {m: {"per_epoch": v, "pre": mean(v[:D]), "post": mean(v[D:]), "adapted": mean(v[D + 1:]),
                       **stat.get(m, {})} for m, v in realized.items()}
        for m in online:
            ctx.save_text(f"policies/{sc}_{m}_final.py", cur[m])
    usage = llm.usage_summary(ctx.dir / "llm_io.jsonl")
    pct = lambda a, b: 100 * (a / b - 1) if a and b else None      # noqa: E731
    lines = [f"# C 在线进化 — {ctx.run_id}", "",
             f"标定：`{ctx.calib.name}`" + ("（占位值，未经真机测量）" if ctx.calib.placeholder else "")
             + f"；{E} 段、每段 {N} 个任务，第 {D} 段起漂移；在线方法每段搜索 {k} 次；影子验证门槛 {cfg['shadow_margin_pct']}%。", ""]
    head = None
    for sc, r in res.items():
        base = r["static"]
        rows = [[m, d["pre"], d["post"], pct(d["post"], base["post"]), d["adapted"], pct(d["adapted"], base["adapted"]),
                 d.get("deploys", "-"), d.get("rejected", "-"), d.get("rollbacks", "-")] for m, d in r.items()]
        lines += [f"## {sc}：到达率 {cfg['scenarios'][sc]['rate_before']} → {cfg['scenarios'][sc]['rate_after']}"
                  + ("，任务换成 drift 集" if cfg["scenarios"][sc].get("switch_pool") else ""), "",
                  _table(["方法", "漂移前", "漂移后", "对 static%", "适应后（漂移后第 2 段起）", "对 static%", "上线次数", "影子验证拒绝", "回滚"], rows), ""]
        if "llm_greedy" in r and head is None:
            d = pct(r["llm_greedy"]["adapted"], r["retune"]["adapted"])
            head = {"metric": f"{sc}：llm_greedy 适应后的平均完成时间(秒)", "value": r["llm_greedy"]["adapted"],
                    "baseline": "retune（在线调参）", "baseline_value": r["retune"]["adapted"], "delta_pct": d,
                    "verdict": (f"在线大模型迭代对在线调参 {d:+.1f}%（{sc}，单个种子）" if d is not None else "有方法崩溃，见 summary")}
    lines += ["- 完成时间为各段平均的平均（秒）；“适应后”去掉了漂移发生的那一段，因为那一段里所有在线方法用的还是漂移前的策略。",
              "- 每段是独立模拟，上一段的排队和缓存状态不带到下一段。", ""]
    if usage["calls"]:
        lines += [f"大模型调用 {usage['calls']} 次（失败 {usage['errors']} 次），输入 {usage['prompt_tokens']} token，"
                  f"输出 {usage['completion_tokens']} token，估算约 {usage.get('cost_cny', 0):.2f} 元。", ""]
    ctx.metrics = {"headline": head or {"metric": "retune 适应后的平均完成时间(秒)", "value": None, "baseline": "", "baseline_value": None,
                                        "delta_pct": None, "verdict": "大模型方案未运行"},
                   "scenarios": res, "llm": usage}
    if llm.is_fake():
        ctx.metrics["headline"]["verdict"] = "假模型，仅验证流程"
    if usage.get("errors"):
        ctx.status = "incomplete"
        ctx.metrics["headline"]["verdict"] = "不完整（大模型调用失败）；" + ctx.metrics["headline"]["verdict"]
    ctx.save_text("summary.md", "\n".join(lines) + "\n")


# ---- F_fidelity：模拟器与真机对照 ------------------------------------------------
def _spearman(a: list[float], b: list[float]) -> float:
    def rank(xs):
        order = sorted(range(len(xs)), key=lambda i: xs[i])
        r = [0.0] * len(xs)
        for k, i in enumerate(order):
            r[i] = float(k)
        return r
    if len(a) < 3:
        return float("nan")
    ra, rb = rank(a), rank(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = (sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb)) ** 0.5
    return num / den if den else float("nan")


@experiment("F_fidelity")
def f_fidelity(ctx: RunContext) -> None:
    """同一份负载、同一个策略文件，分别在三种模拟器和真机上跑，比较绝对值、策略排序和相对差距。

    三种模拟器：占位标定（上真机之前所有结论用的那个）、真机参数 + 原引擎模型（fluid）、真机参数 + 步进模型（step）。
    每个真机格子跑完就落盘到 cells/，中断后用 --resume 续跑不会重复已完成的格子。
    """
    import dataclasses
    import json
    import os

    from rsi.policies.loader import load_policy
    from rsi.real.calibrate import gpu_others
    from rsi.real.runner import RealRunner
    from rsi.sim.calibration import load_calibration
    from rsi.sim.engine import PolicyError, Simulator
    from rsi.traces.io import make_workload

    cfg = ctx.cfg
    cal = ctx.calib
    cal_old = load_calibration(resolve_path(cfg["old_calibration"]))
    # 真机参数但沿用原来的引擎模型，用来区分“参数不准”和“模型结构不对”
    cal_fluid = dataclasses.replace(cal, engine_model="fluid")
    tasks = ctx.traces(cfg.get("split", "evolve"))
    n = cfg["n_tasks"]

    def make_policy(spec: str):
        if spec == "continuum_fitted":
            return baseline("continuum", fit_continuum(ctx.traces("evolve")))
        if "/" in spec:
            return load_policy(resolve_path(spec))
        return baseline(spec)

    keys = ("jct_mean", "jct_p50", "jct_p95", "jct_p99", "cache_hit_rate", "wait_mean", "wait_max", "wait_share",
            "makespan", "mem_util", "mem_peak", "evictions", "forced_evictions", "recompute_token_share")

    def sim(lp, wl, c):
        s = Simulator(wl, c, lp.new(), time_limit=cfg["collapse_s"])
        try:
            m = s.run()
        except PolicyError as e:
            return {"error": str(e)}
        out = {k: m[k] for k in keys}
        out["task_jct"] = {tid: jct for tid, _, jct, _ in s.task_records}
        return out

    cells = []
    for rate in cfg["rates"]:
        for name, spec in cfg["policies"].items():
            cells.append((rate, name, spec, True))
            if name in (cfg.get("no_touch") or []):
                cells.append((rate, name, spec, False))
    results = []
    for rate, name, spec, touch in cells:
        cid = f"r{rate}_{name}{'' if touch else '_notouch'}"
        path = ctx.dir / "cells" / f"{cid}.json"
        if path.exists():
            results.append(json.loads(path.read_text(encoding="utf-8")))
            ctx.log(f"{cid}: 已有结果，跳过")
            continue
        lp = make_policy(spec)
        wl = make_workload(tasks, rate, ctx.seed, n)
        cell = {"id": cid, "rate": rate, "policy": name, "touch": touch,
                "sim_placeholder": sim(lp, wl, cal_old), "sim_fluid": sim(lp, wl, cal_fluid), "sim_step": sim(lp, wl, cal)}
        ctx.log(f"{cid}: 模拟 step={cell['sim_step'].get('jct_mean', float('nan')):.1f}s "
                f"fluid={cell['sim_fluid'].get('jct_mean', float('nan')):.1f}s "
                f"占位={cell['sim_placeholder'].get('jct_mean', float('nan')):.1f}s，开始真机回放")
        others = gpu_others()
        rr = RealRunner(wl, cal, lp.new(), seed=ctx.seed, touch=touch, wall_limit=cfg["collapse_s"],
                        progress=lambda d, tot, now: ctx.log(f"   {d}/{tot} 完成，t={now:.0f}s") if d % 20 == 0 else None)
        pre = rr.engine.metrics().get("num_preemptions_total", 0.0)
        try:
            m = rr.run()
            real = {k: m[k] for k in keys}
            real.update(m["real"])
            real["task_jct"] = {tid: jct for tid, _, jct, _ in rr.task_records}
        except PolicyError as e:
            real = {"error": str(e)}
            import time as _t
            _t.sleep(60)        # 让还在引擎里的请求跑完，不影响下一个格子
        real["engine_preemptions"] = rr.engine.metrics().get("num_preemptions_total", 0.0) - pre
        real["gpu_apps_before"] = others
        real["gpu_apps_after"] = gpu_others()
        cell["real"] = real
        ctx.save_json(f"cells/{cid}.json", cell)
        ctx.save_json(f"turns/{cid}.json", [[t["task"], t["turn"], t["in"], t["out"], t["model_cached"], t["real_cached"],
                                             round(t["start"], 3), round(t["wait"], 3), round(t["ttft"], 4),
                                             round(t["total"], 4), t["touches"], round(t.get("touch_time", 0.0), 4)]
                                            for t in rr.turn_log])
        ctx.log(f"{cid}: 真机 {real.get('jct_mean', float('nan')):.1f}s  命中率 {real.get('cache_hit_rate', float('nan')):.3f}"
                f"  刷新 {real.get('touches', 0)} 次  " + (real.get("error") or ""))
        results.append(cell)

    # ---- 汇总 ----
    def g(c, which, k="jct_mean"):
        return c[which].get(k)

    def err(c, which):
        a, b = g(c, which), g(c, "real")
        return 100.0 * (a - b) / b if a is not None and b is not None else None

    rows, per_rate = [], {}
    for c in results:
        r = c["real"]
        tj = r.get("task_jct") or {}
        sj = c["sim_step"].get("task_jct") or {}
        common = [t for t in tj if t in sj]
        rho = _spearman([tj[t] for t in common], [sj[t] for t in common]) if common else float("nan")
        c["task_rank_corr_step"] = rho
        f = lambda v, p=1: "崩溃" if v is None else f"{v:.{p}f}"
        pct = lambda v: "" if v is None else f"{v:+.1f}%"
        rows.append([c["rate"], c["policy"] + ("" if c["touch"] else "（不刷新）"), f(g(c, "real")),
                     f(g(c, "sim_step")), pct(err(c, "sim_step")), f(g(c, "sim_fluid")), pct(err(c, "sim_fluid")),
                     f(g(c, "sim_placeholder")), pct(err(c, "sim_placeholder")),
                     f(g(c, "real", "cache_hit_rate"), 3), f(g(c, "sim_step", "cache_hit_rate"), 3),
                     f(g(c, "real", "jct_p99")), f(g(c, "sim_step", "jct_p99")),
                     r.get("touches", ""), f(100 * r["cached_lost_share"], 2) + "%" if "cached_lost_share" in r else "",
                     f(rho, 2)])
        if c["touch"]:
            per_rate.setdefault(c["rate"], []).append(c)
    rank_rows, agree = [], []
    base = cfg.get("relative_to", "continuum")
    for rate, cs in per_rate.items():
        ok = [c for c in cs if g(c, "real") is not None]
        ref = next((c for c in ok if c["policy"] == base), None)
        for which in ("sim_step", "sim_fluid", "sim_placeholder"):
            both = [c for c in ok if g(c, which) is not None]
            rho = _spearman([g(c, "real") for c in both], [g(c, which) for c in both])
            agree.append({"rate": rate, "sim": which, "policy_rank_corr": rho, "n": len(both)})
        for c in ok:
            if ref is None or c is ref:
                continue
            rel = lambda which: (100.0 * (g(c, which) - g(ref, which)) / g(ref, which)
                                 if g(c, which) is not None and g(ref, which) is not None else None)
            rank_rows.append([rate, c["policy"], *("" if rel(w) is None else f"{rel(w):+.1f}%"
                                                   for w in ("real", "sim_step", "sim_fluid", "sim_placeholder"))])
    errs = {w: [abs(err(c, w)) for c in results if c["touch"] and err(c, w) is not None]
            for w in ("sim_step", "sim_fluid", "sim_placeholder")}
    mean_abs = {w: (sum(v) / len(v) if v else None) for w, v in errs.items()}
    ctx.metrics.update(cells=[{k: v for k, v in c.items()} for c in results], policy_rank=agree,
                       mean_abs_err_pct=mean_abs,
                       headline={"metric": "步进模型对真机平均完成时间的平均绝对误差(%)", "value": mean_abs["sim_step"],
                                 "baseline": "占位标定的误差(%)", "baseline_value": mean_abs["sim_placeholder"],
                                 "verdict": f"{len(errs['sim_step'])} 个格子"})
    fa = lambda v: "无" if v is None else f"{v:.1f}%"
    summary = [
        f"# F_fidelity 种子 {ctx.seed}：模拟器与真机对照", "",
        f"标定 `{cal.name}`，{cfg.get('split', 'evolve')} 集循环取 {n} 个任务，到达种子 {ctx.seed}。"
        "每个格子是同一份负载、同一个策略文件。时间单位为秒。", "",
        f"平均完成时间的平均绝对误差：步进模型 {fa(mean_abs['sim_step'])}，"
        f"真机参数加原引擎模型 {fa(mean_abs['sim_fluid'])}，占位标定 {fa(mean_abs['sim_placeholder'])}。", "",
        _table(["到达率", "策略", "真机", "步进模型", "误差", "原模型+真机参数", "误差", "占位标定", "误差",
                "真机命中率", "步进命中率", "真机 p99", "步进 p99", "刷新次数", "记账命中但引擎未命中", "逐任务排序相关"], rows), "",
        f"## 相对 {base} 的差距（负数更快）", "",
        _table(["到达率", "策略", "真机", "步进模型", "原模型+真机参数", "占位标定"], rank_rows), "",
        "## 策略排序与真机的一致程度（秩相关，1 为完全一致）", "",
        _table(["到达率", "模拟器", "秩相关", "策略数"], [[a["rate"], a["sim"], a["policy_rank_corr"], a["n"]] for a in agree]), "",
    ]
    ctx.save_text("summary.md", "\n".join(summary) + "\n")
