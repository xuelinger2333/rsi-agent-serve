"""给改代码的大模型的系统提示词。"""
from __future__ import annotations

from rsi.sim.calibration import Calibration

TEMPLATE = """You are improving the scheduling policy of a self-hosted LLM inference server on ONE GPU that serves
many concurrent coding agents. Each agent task ("program") alternates between a model call (a "turn") and a
tool call. While the tool runs, the program's KV cache sits in GPU memory. If the cache is still there when
the tool returns, the next turn only prefills the new tokens; if it was evicted, the whole context is
recomputed. GPU memory for KV cache is limited, so keeping every cache is impossible under load.

The policy is a single Python file defining `class Policy` with exactly these three methods:

    def on_turn_complete(self, p, s) -> (action, ttl_seconds)
        Called when a model call ends and its tool starts.
        "protect": pin this program's cache for ttl_seconds; nobody can evict it until the pin expires.
        "release" or "none": keep the cache but let the engine evict it (least recently used first) when
                   another request needs memory.
        "evict": drop the cache now.
    def on_turn_arrival(self, p, s) -> action
        Called when the tool returns and the next model call joins the queue.
        "protect": pin the cache while queued. "release": evictable while queued. "evict": drop it.
        "none": leave as is (an earlier ttl keeps counting down).
    def priority(self, p, s) -> number
        Queue priority, smaller runs first; ties go to the earlier enqueued request. Evaluated for every
        queued request at each scheduling pass. A queued request starts only if its full context fits in
        memory (after evicting unpinned caches); requests that do not fit are skipped, not blocking others.

`p` (read-only program state): program_id, arrival_time (task arrival), turn_index (model calls finished),
context_tokens, kv_bytes (cache bytes currently held in GPU; 0 if evicted), last_tool (tool just started /
just finished), last_tool_args_len, tool_history (tuple of (tool_name, actual_seconds) for finished tools of
this program), attained_service (GPU seconds this program has used), enqueue_time.
`s` (read-only system state): now, gpu_free_bytes, gpu_total_bytes, queue_len, num_running, stats.
{stats_note}

Engine facts: KV cache costs {kv} bytes per token; the KV budget is {budget_gb:.1f} GB (about {budget_tok} tokens).
{speed}
A pinned cache blocks memory: over-protecting makes other requests wait; under-protecting causes recomputation.

Tool durations observed in the training workload (seconds):
{tool_table}

HARD CONSTRAINTS:
- Standard library only, and only these modules: math, statistics, collections, typing, heapq, bisect,
  itertools, functools, random, operator. No file, network, print, getattr/setattr, dunder attributes, global.
- Each method call must take well under 1 millisecond.
- Do not keep state anywhere except `s.stats`: no instance attributes changed after __init__, no mutated
  module-level variables. Module-level constants (for example a dict of per-tool ttl) are fine.
- At most 200 lines. Keep it readable.
- No task may starve (the longest queue wait must stay under 2x the reference policy's, or 60 s if that is
  larger), and p99 completion time must not be more than 20% worse than the reference policy.

SCORE: mean task completion time (arrival to last model call finished), averaged over several arrival rates
and random seeds; lower is better. combined_score = reference_time / your_time, so above 1.0 beats the
reference (a hand-written Continuum-style policy: per-tool ttl, first-come-first-served by task).
A policy that runs but breaks the starvation or p99 rule gets half of that score; one that cannot run gets 0.

Reply with the complete new policy file in one ```python block. Change the decision logic, not just constants,
when the feedback suggests a structural weakness."""

STATS_OFF = ("`s.stats` is an EMPTY dict on every call in this setting: the policy cannot remember anything "
             "between calls, so all knowledge must be in constants or derived from `p` and `s`.")
STATS_ON = ("`s.stats` is a dict that persists across calls for the lifetime of the server: use it to learn "
            "online, for example per-tool duration statistics from p.tool_history[-1] in on_turn_arrival.")


SPEED_FLUID = """Prefill runs at about {prefill} tokens/s (shared between requests prefilling at the same time). Decode speed
per request by number of running requests: {decode}. At most {max_batch} requests run at once."""

# 真机（step 引擎模型）上测到的行为：prefill 先来先算，并且会挡住所有请求的 decode
SPEED_STEP = """The engine works in steps (measured on the real GPU). Prefill runs at about {prefill} tokens/s and is
first-come-first-served between requests, at most {step} tokens per step. While ANY request is prefilling,
every decoding request emits only one token per step, and a step carrying a full prefill chunk takes about
{chunk_s:.2f} s: recomputing one evicted context of 8000 tokens stalls all running requests for about {stall:.1f} s.
With no prefill in progress each request decodes at {decode}; decode slows
only mildly as more requests run together. At most {max_batch} requests run at once."""


def system_prompt(calib: Calibration, tool_stats: dict, stats_enabled: bool) -> str:
    rows = ["  tool        n     p50     p75     p90     p99"]
    for t, d in tool_stats.items():
        rows.append(f"  {t:10} {d['n']:4d} {d['p50']:7.2f} {d['p75']:7.2f} {d['p90']:7.2f} {d['p99']:7.2f}")
    decode = ", ".join(f"{k}: {v} tok/s" for k, v in sorted(calib.decode_tps.items()))
    if calib.engine_model == "step":
        pre = lambda n: calib.step_overhead * -(-n // calib.step_tokens) + calib.prefill_a * n + calib.prefill_b * n * n
        speed = SPEED_STEP.format(prefill=int(calib.prefill_tps), step=calib.step_tokens, chunk_s=pre(calib.step_tokens),
                                  stall=pre(8000), max_batch=calib.max_batch,
                                  decode=f"about {calib.decode_tps[1]:.0f} tok/s alone and {calib.decode_tps[16]:.0f} tok/s with 16 running")
    else:
        speed = SPEED_FLUID.format(prefill=int(calib.prefill_tps), decode=decode, max_batch=calib.max_batch)
    return TEMPLATE.format(
        stats_note=STATS_ON if stats_enabled else STATS_OFF,
        kv=calib.kv_bytes_per_token, budget_gb=calib.kv_budget_bytes / 2 ** 30,
        budget_tok=calib.kv_budget_bytes // calib.kv_bytes_per_token, speed=speed, tool_table="\n".join(rows))
