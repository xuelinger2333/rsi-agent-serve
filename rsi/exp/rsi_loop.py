"""阶段 R：让大模型改"搜索方法"本身，逐代比较（Q5）。

内层：greedy_search（补丁输出 + 提前停止），由大模型改策略代码。
外层：另一位大模型（同一个 API）读上一代搜索的记录，改写搜索方法（一个 JSON），下一代用同样的调用次数上限再搜。
外层只能改 METHOD_DOC 里列出的字段；评分规则、模拟器、负载、select 集都碰不到。

每一代在 search_seeds 个种子上各搜一次。新方法在搜索用的负载（evolve 集）上的平均成绩更好才保留。
对照：第 0 代方法原样再跑一遍（只多花算力，不改方法），用来区分"方法变好"和"多试了一轮"。
select 集的成绩只用于报告，不给外层看。
"""
from __future__ import annotations

import gzip
import json
import os
import shutil
import statistics

from rsi.baselines.build import baseline, fit_continuum, tune_continuum
from rsi.eval.scoring import EvalSpec, evaluate
from rsi.exp.experiments import _table
from rsi.exp.runner import RunContext, experiment
from rsi.paths import BASELINE_DIR, resolve
from rsi.policies.loader import load_source, render_with_params
from rsi.traces.io import tool_stats

REPLY_SENTENCE = "Reply with the complete new policy file in one ```python block. "

METHOD_DOC = """The search method is a JSON object with exactly these fields:
  start             "fitted" or "tuned": the policy the search starts from. "fitted" is the reference Continuum policy
                    (per-tool ttl fitted offline). "tuned" is the same policy after {trials} trials of numeric Bayesian
                    optimisation of its 5 parameters (uses simulator time only, no inner LLM calls).
  guidance          free text, at most 1500 characters, appended to the inner LLM's system prompt. Use it to steer what
                    kind of changes the inner LLM tries. Empty string for none.
  temperature       0.2 to 1.2: sampling temperature of the inner LLM.
  parallel          1 to 8: children generated from the same parent in one round (they all see the same prompt).
  history_len       0 to 20: how many recent attempts (one line each: change -> result) are shown to the inner LLM.
  max_change_lines  3 to 40: the size limit stated in the instruction ("alter at most about N lines").
  patience          8 to {calls}: stop after this many consecutive candidates without a gain of at least 0.1%.
Fixed, you cannot change these: at most {calls} inner LLM calls per search; every round starts from the best valid
policy found so far, asks for ONE change as a search/replace patch, and keeps a child only if it is valid and faster;
the scoring rules, the simulator and the workloads."""


def clamp_method(m: dict, base: dict, calls: int) -> dict:
    """外层给的方法只取认识的字段，并夹到允许范围内；缺的字段沿用当前方法。"""
    out = dict(base)
    if m.get("start") in ("fitted", "tuned"):
        out["start"] = m["start"]
    if isinstance(m.get("guidance"), str):
        out["guidance"] = m["guidance"].strip()[:1500]
    for key, lo, hi, cast in (("temperature", 0.2, 1.2, float), ("parallel", 1, 8, int), ("history_len", 0, 20, int),
                              ("max_change_lines", 3, 40, int), ("patience", 8, calls, int)):
        try:
            out[key] = min(hi, max(lo, cast(m[key])))
        except (KeyError, TypeError, ValueError):
            pass
    return out


def parse_meta(reply: str) -> dict:
    i, j = reply.find("{"), reply.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("no JSON object in reply")
    obj = json.loads(reply[i:j + 1])
    if not isinstance(obj.get("method"), dict):
        raise ValueError("reply has no 'method' object")
    return obj


@experiment("R_rsi")
def r_rsi(ctx: RunContext) -> None:
    from rsi.evolve import llm, search
    from rsi.evolve.evaluator import context, score_source
    from rsi.evolve.prompt import system_prompt

    cfg = ctx.cfg
    calls, trials, sseeds = cfg["calls"], cfg["tune_trials"], cfg["search_seeds"]
    evolve, select = ctx.traces("evolve"), ctx.traces("select")
    tstats = tool_stats(evolve)
    fitted = fit_continuum(evolve)
    cont_src = render_with_params((BASELINE_DIR / "continuum.py").read_text(encoding="utf-8"), fitted)
    arch = ctx.dir / "archive"
    for d in ("archive", "searches", "methods", "tuned", "policies"):
        (ctx.dir / d).mkdir(exist_ok=True)
    evals_log, llm_log = arch / "evals.jsonl", arch / "llm_io.jsonl"
    for p in (evals_log, llm_log):          # 续跑：把压缩过的日志解回来，花费统计才连续
        gz = p.with_name(p.name + ".gz")
        if gz.exists() and not p.exists():
            with gzip.open(gz, "rb") as s, open(p, "wb") as d:
                shutil.copyfileobj(s, d)
            gz.unlink()
    os.environ["RSI_LLM_LOG"] = str(llm_log)
    os.environ["RSI_LLM_BUDGET_CNY"] = str(cfg["llm_budget_cny"])
    system = system_prompt(ctx.calib, tstats, stats_enabled=False)
    assert REPLY_SENTENCE in system
    system = system.replace(REPLY_SENTENCE, "")      # 补丁模式下不要求输出整份文件
    ctx.save_text("archive/system_prompt.txt", system)
    doc = METHOD_DOC.format(trials=trials, calls=calls)
    seed_state: dict = {}

    def use_seed(seed: int) -> dict:
        """切到某个种子的评估上下文（evolve 集的到达种子随之变化），并准备好两个起点和 select 集的参考。"""
        cpath = arch / f"eval_context_s{seed}.json"
        if not cpath.exists():
            ctx.save_json(f"archive/eval_context_s{seed}.json", {
                "traces": str(resolve(cfg["traces"]["evolve"])), "calibration": str(resolve(cfg["calibration"])),
                "rates": cfg["rates"], "seeds": [1000 * seed + i for i in range(cfg["arrival_seeds"])],
                "n_tasks": cfg.get("n_tasks"), "stats_enabled": False, "ref_params": fitted, "evals_log": str(evals_log)})
        os.environ["RSI_EVAL_CONTEXT"] = str(cpath)
        st = context()
        if seed in seed_state:
            return seed_state[seed]
        spec_e, ref_e = st["spec"], st["ref"]
        spec_s = EvalSpec(select, ctx.calib, cfg["rates"], [s + 500 for s in spec_e.seeds], n_tasks=cfg.get("n_tasks"))
        ref_s = evaluate(baseline("continuum", fitted), spec_s)
        tfile = ctx.dir / "tuned" / f"s{seed}.py"
        if not tfile.exists():
            ctx.log(f"seed {seed}: numeric tuning, {trials} trials")
            params, _, _ = tune_continuum(evolve, spec_e, ref_e, trials, seed)
            ctx.save_text(f"tuned/s{seed}.py", render_with_params(
                (BASELINE_DIR / "continuum.py").read_text(encoding="utf-8"), params))
        tuned_src = tfile.read_text(encoding="utf-8")
        S = {"ref_e": ref_e, "spec_s": spec_s, "ref_s": ref_s,
             "fitted": (cont_src, score_source(cont_src, arm="start_fitted", log=False)),
             "tuned": (tuned_src, score_source(tuned_src, arm="start_tuned", log=False))}
        rs = evaluate(load_source(tuned_src), spec_s, ref_s)
        S["tuned_e"] = 100 * (S["tuned"][1]["jct_mean"] / ref_e["jct_mean"] - 1)
        S["tuned_s"] = 100 * (rs["jct_mean"] / ref_s["jct_mean"] - 1)
        seed_state[seed] = S
        return S

    class OutOfBudget(Exception):
        pass

    def run_search(label: str, method: dict, seed: int) -> dict:
        f = ctx.dir / "searches" / f"{label}_s{seed}.json"
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8"))
        S = use_seed(seed)
        tag = f"{label}_s{seed}"
        src0, rec0 = S[method["start"]]
        sys_m = system + (f"\n\nADDITIONAL GUIDANCE FOR THIS SEARCH:\n{method['guidance']}" if method["guidance"] else "")
        ctx.log(f"{tag}: search, start={method['start']}, up to {calls} calls")
        res = search.greedy_search(sys_m, src0, rec0, calls, method["temperature"], parallel=method["parallel"],
                                   history_len=method["history_len"], arm=tag, diff=True, patience=method["patience"],
                                   max_change_lines=method["max_change_lines"], max_tokens=900)
        if res["stop"] == "budget":
            raise OutOfBudget(tag)
        rs = evaluate(load_source(res["best_source"]), S["spec_s"], S["ref_s"])
        att = res["attempts"]
        u = llm.usage_summary(llm_log)["by_tag"].get(tag, {})
        out = {"label": label, "seed": seed, "start": method["start"],
               "start_gain": 100 * (rec0["jct_mean"] / S["ref_e"]["jct_mean"] - 1),
               "evolve_gain": 100 * (res["best"]["jct_mean"] / S["ref_e"]["jct_mean"] - 1),
               "select_gain": 100 * (rs["jct_mean"] / S["ref_s"]["jct_mean"] - 1), "select_valid": rs["valid"],
               "tuned_evolve_gain": S["tuned_e"], "tuned_select_gain": S["tuned_s"],
               "n_calls": res["n_calls"], "stop": res["stop"],
               "n_accepted": sum(a["accepted"] for a in att), "n_valid": sum(a["valid"] for a in att),
               "n_patch_failed": sum(any(r.startswith("patch_failed") for r in a["reasons"]) for a in att),
               "last_gain_at": max((a["i"] + 1 for a in att if a["accepted"]), default=0),
               "prompt_tokens": u.get("prompt_tokens", 0), "completion_tokens": u.get("completion_tokens", 0),
               "cost_est": llm.cost_of(u) if u and not llm.is_fake() else 0.0,
               "attempts": att, "best_source": res["best_source"]}
        ctx.save_text(f"policies/{tag}.py", res["best_source"])
        ctx.save_json(f"searches/{label}_s{seed}.json", out)
        ctx.log(f"{tag}: evolve {out['evolve_gain']:+.1f}%, select {out['select_gain']:+.1f}%, "
                f"{out['n_calls']} calls ({out['stop']}), est {out['cost_est']:.3f} CNY")
        return out

    def run_gen(label: str, method: dict) -> dict:
        rs = [run_search(label, method, s) for s in sseeds]
        return {"label": label, "method": method, "runs": rs,
                "evolve_mean": statistics.mean(r["evolve_gain"] for r in rs),
                "select_mean": statistics.mean(r["select_gain"] for r in rs),
                "calls": sum(r["n_calls"] for r in rs), "cost_est": sum(r["cost_est"] for r in rs)}

    def brief(g: dict) -> str:
        m = dict(g["method"], guidance=g["method"]["guidance"][:300])
        return (f"- {g['label']}: method {json.dumps(m, ensure_ascii=False)} -> best found, mean over seeds "
                f"{g['evolve_mean']:+.1f}% (per seed: " + ", ".join(f"{r['evolve_gain']:+.1f}%" for r in g["runs"]) + ")")

    def packet(cur: dict, past: list[dict]) -> str:
        rows = ["| seed | start policy | best found | numeric tuning alone | inner calls used | stopped by | accepted | valid | patch failed | last gain at call |",
                "|---|---|---|---|---|---|---|---|---|---|"]
        detail = []
        for r in cur["runs"]:
            rows.append(f"| {r['seed']} | {r['start_gain']:+.1f}% | {r['evolve_gain']:+.1f}% | {r['tuned_evolve_gain']:+.1f}% | "
                        f"{r['n_calls']} | {r['stop']} | {r['n_accepted']} | {r['n_valid']} | {r['n_patch_failed']} | {r['last_gain_at']} |")
            lines = []
            for a in r["attempts"]:
                res = (f"{a['delta_pct']:+.1f}% vs parent" if a["delta_pct"] is not None else "did not run")
                res += " ACCEPTED" if a["accepted"] else ("" if a["valid"] else f" INVALID ({'; '.join(a['reasons'])[:100]})")
                lines.append(f"  {a['i'] + 1}. {a['change'][:140]} -> {res}")
            detail.append(f"Seed {r['seed']}:\n" + "\n".join(lines))
        earlier = "\n".join(brief(g) + (" [kept]" if g.get("kept") else " [rejected: not better than the method in use]")
                            for g in past) or "- (none)"
        return f"""You are the outer loop of an automated system that improves a scheduling policy for an LLM inference server.
An inner LLM edits the policy code. You do NOT edit the policy. Your job is to read the record of the last round of
searches and change the SEARCH METHOD, so that the next round, with the same limit on inner LLM calls, ends with a
faster policy.

## What the inner LLM is told (its system prompt, verbatim)
<<<
{system}
>>>

## The search method
{doc}

## Method in use ({cur['label']})
{json.dumps(cur['method'], ensure_ascii=False, indent=1)}

## Results of the method in use
One search per seed. All percentages are mean task completion time relative to the reference Continuum policy on the
search workload; negative is faster. "numeric tuning alone" is the "tuned" start policy, shown for comparison.
{chr(10).join(rows)}
Mean of "best found" over seeds: {cur['evolve_mean']:+.1f}%

## Every attempt of the inner LLM in these searches
{chr(10).join(detail)}

## Methods tried before
{earlier}

## Your answer
Reply with ONE JSON object and nothing else:
{{"diagnosis": "<why the searches ended where they did, tied to the numbers above, at most 120 words>",
 "method": {{"start": ..., "guidance": ..., "temperature": ..., "parallel": ..., "history_len": ..., "max_change_lines": ..., "patience": ...}},
 "expect": "<one sentence: what you expect to observe next round if you are right>"}}"""

    def propose(label: str, cur: dict, past: list[dict]) -> dict:
        f = ctx.dir / "methods" / f"{label}.json"
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8"))
        text = packet(cur, past)
        ctx.save_text(f"methods/{label}_packet.md", text)
        out = {"label": label, "from": cur["label"], "diagnosis": "", "expect": "", "method": cur["method"], "error": None}
        for attempt in range(2):
            if llm.is_fake():
                reply = json.dumps({"diagnosis": "fake", "expect": "fake", "method": dict(cur["method"], start="tuned")})
            else:
                try:
                    reply = llm.chat([{"role": "user", "content": text}], temperature=cfg["meta_temperature"],
                                     tag="meta", max_tokens=1200)
                except llm.BudgetExceeded:
                    raise OutOfBudget(label)
            ctx.save_text(f"methods/{label}_reply{attempt + 1}.txt", reply)
            try:
                obj = parse_meta(reply)
            except ValueError as e:
                out["error"] = str(e)
                continue
            out.update(diagnosis=str(obj.get("diagnosis", "")), expect=str(obj.get("expect", "")), error=None,
                       raw_method=obj["method"], method=clamp_method(obj["method"], cur["method"], calls))
            break
        ctx.save_json(f"methods/{label}.json", out)
        ctx.log(f"{label}: proposed method " + json.dumps(dict(out["method"], guidance=out["method"]["guidance"][:80]),
                                                         ensure_ascii=False))
        return out

    method0 = clamp_method(cfg["method0"], {"start": "fitted", "guidance": "", "temperature": 0.8, "parallel": 4,
                                            "history_len": 8, "max_change_lines": 10, "patience": 16}, calls)
    gens, proposals, control, note = [], [], None, ""
    try:
        cur = run_gen("g0", method0)
        cur["kept"] = True
        gens.append(cur)
        for k in range(1, cfg["generations"] + 1):
            prop = propose(f"g{k}", cur, [g for g in gens if g is not cur])
            proposals.append(prop)
            if prop["method"] == cur["method"]:
                ctx.log(f"g{k}: the proposal is identical to the method in use; nothing to run")
                continue
            g = run_gen(f"g{k}", prop["method"])
            g["kept"] = g["evolve_mean"] < cur["evolve_mean"]
            gens.append(g)
            if g["kept"]:
                cur = g
            if k == cfg.get("control_after", 1):     # 对照：第 0 代方法原样再跑一遍
                control = run_gen("c0", method0)
    except OutOfBudget as e:
        note = f"大模型花费到了上限（{cfg['llm_budget_cny']} 元，按 .env 单价估算），停在 {e}"
        ctx.log(note)
        ctx.status = "incomplete"

    usage = llm.usage_summary(llm_log) if llm_log.exists() else {"calls": 0}
    cost = usage.get("cost_cny", 0.0) if not llm.is_fake() else 0.0
    slim = lambda g: {k: (v if k != "runs" else [{kk: vv for kk, vv in r.items() if kk not in ("attempts", "best_source")}
                                                  for r in v]) for k, v in g.items()}     # noqa: E731
    g0, last = (gens[0] if gens else None), (cur if gens else None)
    head = {"metric": "最终保留的搜索方法找到的策略，相对默认 Continuum 的完成时间变化(%)，select 集，各种子平均",
            "value": last["select_mean"] if last else None, "baseline": "第 0 代搜索方法",
            "baseline_value": g0["select_mean"] if g0 else None, "delta_pct": None,
            "verdict": "假模型，仅验证流程" if llm.is_fake() else
            (f"保留到 {last['label']}；" + ("；".join(f"{g['label']} {g['select_mean']:+.1f}%" for g in gens))
             + (f"；对照（第 0 代重跑）{control['select_mean']:+.1f}%" if control else "") if gens else "没有跑完第 0 代")}
    if note:
        head["verdict"] = "不完整：" + note + "；" + head["verdict"]
    ctx.metrics = {"headline": head, "generations": [slim(g) for g in gens], "control": slim(control) if control else None,
                   "proposals": proposals, "llm": usage, "llm_cost": cost,
                   "llm_model": "fake" if llm.is_fake() else llm.settings()["model"]}

    rows = []
    for g in gens + ([control] if control else []):
        m = g["method"]
        rows.append([g["label"] + ("（对照）" if g is control else ""), m["start"],
                     " / ".join(f"{r['evolve_gain']:+.1f}" for r in g["runs"]), f"{g['evolve_mean']:+.1f}",
                     " / ".join(f"{r['select_gain']:+.1f}" for r in g["runs"]), f"{g['select_mean']:+.1f}",
                     g["calls"], f"{g['cost_est']:.2f}", "-" if g is control else ("是" if g.get("kept") else "否")])
    out = [f"# R 搜索方法自我改进 — {ctx.run_id}", "",
           f"标定 `{ctx.calib.name}`；到达率 {cfg['rates']}；每次搜索最多 {calls} 次大模型调用；种子 {sseeds}；"
           f"大模型 {ctx.metrics['llm_model']}（改策略和改搜索方法是同一个模型）。", "",
           f"**结论：{head['verdict']}**", "",
           "数值是策略的平均完成时间相对默认 Continuum 的变化（%），负数更快；每格几个数按种子顺序排列。", "",
           _table(["代", "起点", "evolve 集（搜索时看到）", "平均", "select 集（没见过）", "平均", "调用次数", "估算花费(元)", "保留"], rows), ""]
    if gens:
        r0 = gens[0]["runs"]
        out += ["参照：只做数值调参、不用大模型，select 集上是 " + " / ".join(f"{r['tuned_select_gain']:+.1f}" for r in r0)
                + f"，平均 {statistics.mean(r['tuned_select_gain'] for r in r0):+.1f}。", ""]
    for p in proposals:
        m = p["method"]
        out += [f"## {p['label']} 的方法（由大模型根据 {p['from']} 的记录提出）", "",
                f"- 诊断：{p['diagnosis'] or '（没有给出可解析的回复：' + str(p['error']) + '）'}",
                f"- 预期：{p['expect']}",
                "- 方法：`" + json.dumps({k: v for k, v in m.items() if k != 'guidance'}, ensure_ascii=False) + "`",
                "- 给内层模型追加的指导：" + (m["guidance"] or "（无）"), ""]
    out += [f"大模型调用 {usage.get('calls', 0)} 次，输入 {usage.get('prompt_tokens', 0)} token（命中缓存 "
            f"{usage.get('prompt_cache_hit_tokens', 0)}），输出 {usage.get('completion_tokens', 0)} token，"
            f"按 .env 单价估算约 {cost:.2f} 元。", "",
            "- 每次搜索的逐次尝试在 `searches/`，外层看到的材料和原始回复在 `methods/`，各搜索的最终策略在 `policies/`。", ""]
    ctx.save_text("summary.md", "\n".join(out) + "\n")
    for p in (evals_log, llm_log):
        if p.exists():
            with open(p, "rb") as s, gzip.open(str(p) + ".gz", "wb") as d:
                shutil.copyfileobj(s, d)
            p.unlink()
