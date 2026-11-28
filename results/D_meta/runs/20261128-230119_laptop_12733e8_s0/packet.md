You are reviewing an automated search that tried, and failed, to improve a scheduling policy with an LLM.
Your job is NOT to write a better policy. Your job is to work out why the SEARCH PROCEDURE failed and how to change the
search procedure and/or the evaluation so that it can succeed.

## What the inner LLM was told (its system prompt, verbatim)
<<<
You are improving the scheduling policy of a self-hosted LLM inference server on ONE GPU that serves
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
`s.stats` is an EMPTY dict on every call in this setting: the policy cannot remember anything between calls, so all knowledge must be in constants or derived from `p` and `s`.

Engine facts: KV cache costs 57344 bytes per token; the KV budget is 6.0 GB (about 112347 tokens).
Prefill runs at about 6000 tokens/s (shared between requests prefilling at the same time). Decode speed
per request by number of running requests: 1: 55 tok/s, 2: 52 tok/s, 4: 48 tok/s, 8: 42 tok/s, 16: 33 tok/s, 32: 22 tok/s. At most 32 requests run at once.
A pinned cache blocks memory: over-protecting makes other requests wait; under-protecting causes recomputation.

Tool durations observed in the training workload (seconds):
  tool        n     p50     p75     p90     p99
  bash        172    0.57    1.02    7.89   25.32
  edit        149    0.10    0.13    0.17    0.25
  grep        146    0.27    0.39    0.60    1.34
  install       2   29.23   29.23   29.23   29.23
  read_file   256    0.08    0.10    0.14    0.23
  run_tests   141   16.82   40.05   84.47  241.21

HARD CONSTRAINTS (violating any gives score 0):
- Standard library only, and only these modules: math, statistics, collections, typing, heapq, bisect,
  itertools, functools, random, operator. No file, network, print, getattr/setattr, dunder attributes, global.
- Each method call must take well under 1 millisecond.
- Do not keep state anywhere except `s.stats`: no instance attributes changed after __init__, no mutated
  module-level variables. Module-level constants (for example a dict of per-tool ttl) are fine.
- At most 200 lines. Keep it readable.
- No task may starve (max queue wait > 20x the mean), and p99 completion time must not be more than 20%
  worse than the reference policy.

SCORE: mean task completion time (arrival to last model call finished), averaged over several arrival rates
and random seeds; lower is better. combined_score = reference_time / your_time, so above 1.0 beats the
reference (a hand-written Continuum-style policy: per-tool ttl, first-come-first-served by task).

Reply with the complete new policy file in one ```python block. Change the decision logic, not just constants,
when the feedback suggests a structural weakness.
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
| arm | candidates | ran | valid | best valid JCT vs reference | raw JCT / reference (all that ran): min, p10, median, p90 | invalid reasons (count of candidates) |
|---|---|---|---|---|---|---|
| continuum_tuned | 100 | 100 | 8 | -1.4% | 0.97, 0.98, 1.10, 5.74 | (not recorded) |
| random_search | 100 | 100 | 0 | none valid | 0.96, 1.54, 4.63, 6.32 | tail=97, starvation=36 |
| best_of_n | 100 | 92 | 2 | +5.9% | 1.06, 1.78, 5.62, 6.74 | tail=89, starvation=36, banned_name=4, policy_error=2, missing_class=1, syntax_error=1 |
| evolve | 101 | 98 | 2 | -0.4% | 1.00, 2.26, 6.28, 6.49 | tail=94, starvation=10, policy_error=2, banned_name=1 |

After 100 iterations the evolve arm returned a policy equal to the reference to within 1%.

## Feedback text the reference policy received
mean JCT 170.6s vs reference Continuum 170.6s (+0.0%; negative is better)
arrival rate 0.1/s: JCT 147.3s (ref 147.3), p99 905s (ref 905), queue wait 0.1% of JCT, cache recompute 0.9% of JCT, cache hit rate 0.96, peak memory 100%, forced evictions 0
  cache hit rate by preceding tool: bash=0.99, edit=1.00, grep=1.00, install=1.00, read_file=1.00, run_tests=0.77
arrival rate 0.13/s: JCT 156.2s (ref 156.2), p99 910s (ref 910), queue wait 1.2% of JCT, cache recompute 2.6% of JCT, cache hit rate 0.91, peak memory 100%, forced evictions 0
  cache hit rate by preceding tool: bash=0.97, edit=0.99, grep=0.99, install=1.00, read_file=1.00, run_tests=0.49
arrival rate 0.16/s: JCT 208.1s (ref 208.1), p99 948s (ref 948), queue wait 17.2% of JCT, cache recompute 5.3% of JCT, cache hit rate 0.82, peak memory 100%, forced evictions 4
  cache hit rate by preceding tool: bash=0.94, edit=0.96, grep=0.95, install=1.00, read_file=0.96, run_tests=0.16

## 3 randomly chosen LLM-written candidates with their diagnostics
Candidate from `best_of_n` (verdict under the rules in force: INVALID, score 0; reasons: rate=0.1 seed=1001: starvation: max wait 111s vs mean 4.3s; rate=0.13 seed=1000: tail: p99 3338s vs ref 907s; rate=0.13 seed=1001: tail: p99 3371s vs ref 913s)
```python
"""SRPT-by-service priority + pressure-aware per-tool TTL.

Structural changes vs. the Continuum reference:

1. Priority is SRPT on *attained GPU service* (least served first), not FCFS on
   task arrival_time. Short tasks (in total work) finish first, which is known
   near-optimal for mean completion time. A task that has never run has
   attained_service == 0, so it can never be starved by already-running work.
2. An aging term (AGING_RATE * queue-wait) prevents a task from being starved
   by a stream of newly-arriving (attained_service == 0) tasks: after waiting
   ~2x its own service, its priority value drops below any fresh task.
3. Per-tool TTLs are capped low for run_tests / install (the huge-context,
   low-hit-rate tools) instead of pinned for their full p90. Pinning an 84s
   test-context cache is what collapses run_tests hit rate from 0.77 to 0.16
   in the reference.
4. TTLs scale down under memory pressure (derived from s.gpu_free_bytes) and
   for programs whose own KV is >50% of GPU, so we never pin the biggest
   caches during a crunch.
5. on_turn_arrival returns "none": the queue already keeps the cache as
   evictable-LRU, and pinning while queued blocks prefill of running programs.
"""

import math  # noqa: F401  (whitelisted; kept for readability of scaling code)

# p90-ish TTLs for short tools (cheap to pin, high reuse).
# run_tests / install capped well below their long-tail because their contexts
# are the largest and their hit rate collapses under load.
TTL_BY_TOOL = {
    'read_file': 0.20,
    'edit':      0.20,
    'grep':      0.60,
    'bash':      1.20,
    'install':   8.00,
    'run_tests': 12.00,
}
DEFAULT_TTL = 1.0
MAX_TTL = 20.0
KV_PER_TOKEN = 57344
AGING_RATE = 0.5  # GPU-seconds of priority credit per second of queue waiting


class Policy:
    def on_turn_complete(self, p, s):
        ttl = TTL_BY_TOOL.get(p.last_tool, DEFAULT_TTL)

        # Pressure scaling: shrink TTLs when GPU memory is tight.
        total = s.gpu_total_bytes or 1
        free_frac = s.gpu_free_bytes / total
        if free_frac < 0.05:
            ttl *= 0.25
        elif free_frac < 0.20:
            ttl *= 0.5

        # Programs whose own context is > half of GPU: cap TTL hard.
        if p.context_tokens * KV_PER_TOKEN > 0.5 * total:
            ttl = min(ttl, 0.5)

        if ttl <= 0.01:
            return ("release", 0.0)
        return ("protect", min(ttl, MAX_TTL))

    def on_turn_arrival(self, p, s):
        # Leave the earlier TTL running; the cache is still LRU-resident.
        # Pinning while queued would block prefill of running programs.
        return "none"

    def priority(self, p, s):
        # SRPT on attained GPU service, with aging to bound queue wait.
        # Smaller runs first; a never-run task (service 0) always leads.
        wait = s.now - p.enqueue_time
        return p.attained_service - AGING_RATE * wait
```
Diagnostics:
mean JCT 949.3s vs reference Continuum 170.6s (+456.6%; negative is better)
arrival rate 0.1/s: JCT 154.0s (ref 147.3), p99 907s (ref 905), queue wait 1.4% of JCT, cache recompute 3.1% of JCT, cache hit rate 0.93, peak memory 100%, forced evictions 0
  cache hit rate by preceding tool: bash=0.95, edit=0.97, grep=0.98, install=0.50, read_file=0.98, run_tests=0.74
arrival rate 0.13/s: JCT 1181.8s (ref 156.2), p99 3355s (ref 910), queue wait 76.4% of JCT, cache recompute 9.3% of JCT, cache hit rate 0.30, peak memory 100%, forced evictions 0
  cache hit rate by preceding tool: bash=0.36, edit=0.26, grep=0.35, install=0.00, read_file=0.37, run_tests=0.09
arrival rate 0.16/s: JCT 1512.2s (ref 208.1), p99 3608s (ref 948), queue wait 80.7% of JCT, cache recompute 7.9% of JCT, cache hit rate 0.24, peak memory 100%, forced evictions 0
  cache hit rate by preceding tool: bash=0.30, edit=0.22, grep=0.29, install=0.00, read_file=0.28, run_tests=0.08
Candidate from `evolve` (verdict under the rules in force: INVALID, score 0; reasons: rate=0.1 seed=1001: tail: p99 1513s vs ref 905s; rate=0.13 seed=1000: tail: p99 3662s vs ref 907s; rate=0.13 seed=1001: tail: p99 3405s vs ref 913s)
```python
"""Cache-aware scheduling policy for LLM inference server.

Structural changes vs previous attempts:
- On arrival, RELEASE the cache (not protect). Pinning caches while queued
  was the dominant failure: at 0.13-0.16/s the queue grows, pinned caches
  block admission, and every cycle recomputes. Releasing lets the engine LRU
  evict the coldest cache, and the arriving request prefills only its own
  delta (cheap: ~context_tokens/6000 s, shared).
- On turn complete, protect only for tools whose duration is short enough
  that a pin is unlikely to outlive the tool while memory is scarce.
  For long tools (run_tests, install), release — the pin would block for
  tens of seconds while many other requests need memory.
- Priority: shortest-remaining-context first (SRPT-ish) with strong aging.
  Small contexts cheap to prefill and cheap to run, so start them early.
  Aging term guarantees no starvation: after WAIT_CAP seconds of wait, a
  request outranks everything.
"""

PARAMS = {
    # TTL by preceding tool: aim near p50/p75 of the tool, but only pin
    # when the tool is short enough to be worth the risk of blocking.
    'ttl_by_tool': {
        'bash': 0.6,
        'edit': 0.10,
        'grep': 0.30,
        'install': 0.0,       # too long: don't pin
        'read_file': 0.08,
        'run_tests': 0.0,     # too long: don't pin
    },
    'default_ttl': 0.3,
    'max_ttl': 1.5,
    # Memory-pressure thresholds (fraction of total KV budget).
    'tight_free_frac': 0.20,   # below this, shrink ttl
    'tight_ttl_scale': 0.3,
    'no_pin_free_frac': 0.05,  # below this, never pin
    # Skip pin if the cache itself is a large fraction of the budget.
    'big_cache_frac': 0.35,
    # Priority: SRPT-flavored with aging.
    'aging_slope': 2.0,        # priority -= slope * wait (seconds)
    'service_penalty': 0.02,   # priority += this * attained_service
}

KV_PER_TOKEN = 57344
KV_BUDGET = 6.0 * (1 << 30)


class Policy:
    def on_turn_complete(self, p, s):
        tool = p.last_tool
        ttl = PARAMS['ttl_by_tool'].get(tool, PARAMS['default_ttl'])

        if ttl <= 0.0:
            # Long tool: keep cache evictable so memory is free for others.
            return ("release", 0.0)

        total = s.gpu_total_bytes or KV_BUDGET
        free_frac = s.gpu_free_bytes / total

        if free_frac < PARAMS['no_pin_free_frac']:
            return ("release", 0.0)

        if free_frac < PARAMS['tight_free_frac']:
            ttl *= PARAMS['tight_ttl_scale']

        if ttl > PARAMS['max_ttl']:
            ttl = PARAMS['max_ttl']

        # Don't pin a cache that is a large share of the budget.
        if p.kv_bytes > PARAMS['big_cache_frac'] * total:
            return ("release", 0.0)

        if ttl < 0.03:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        # Always release on arrival. Pinned queued caches were the main
        # source of head-of-line blocking in prior attempts.
        if p.kv_bytes <= 0:
            return "none"
        return "release"

    def priority(self, p, s):
        # SRPT: shorter context first, plus aging to prevent starvation.
        # Base term: context_tokens scaled small so aging dominates at high wait.
        base = p.context_tokens * 0.001  # ~0.1..1.0 range for 100..1000 tokens? actually tokens are large
        # attained_service penalty: heavily served tasks yield.
        base += PARAMS['service_penalty'] * p.attained_service
        # Aging: subtract slope * wait, so waiting requests rise.
        waited = s.now - p.enqueue_time
        if waited < 0.0:
            waited = 0.0
        base -= PARAMS['aging_slope'] * waited
        return base```
Diagnostics:
mean JCT 1157.4s vs reference Continuum 170.6s (+578.6%; negative is better)
arrival rate 0.1/s: JCT 238.0s (ref 147.3), p99 1208s (ref 905), queue wait 17.8% of JCT, cache recompute 9.0% of JCT, cache hit rate 0.80, peak memory 100%, forced evictions 0
  cache hit rate by preceding tool: bash=0.82, edit=0.84, grep=0.85, install=0.31, read_file=0.84, run_tests=0.64
arrival rate 0.13/s: JCT 1475.4s (ref 156.2), p99 3533s (ref 910), queue wait 78.5% of JCT, cache recompute 9.8% of JCT, cache hit rate 0.15, peak memory 100%, forced evictions 0
  cache hit rate by preceding tool: bash=0.16, edit=0.16, grep=0.15, install=0.00, read_file=0.16, run_tests=0.09
arrival rate 0.16/s: JCT 1758.9s (ref 208.1), p99 3780s (ref 948), queue wait 81.6% of JCT, cache recompute 8.5% of JCT, cache hit rate 0.12, peak memory 100%, forced evictions 0
  cache hit rate by preceding tool: bash=0.13, edit=0.14, grep=0.13, install=0.00, read_file=0.13, run_tests=0.07
Candidate from `best_of_n` (verdict under the rules in force: INVALID, score 0; reasons: rate=0.1 seed=1001: tail: p99 1563s vs ref 905s; rate=0.13 seed=1000: tail: p99 2787s vs ref 907s; rate=0.13 seed=1001: tail: p99 2777s vs ref 913s)
```python
"""Continuum-style tool-aware TTL policy with aging-based priority.

Key changes vs reference:
- Priority uses arrival_time + aging term so long-waiting tasks jump ahead
  (prevents starvation), and prefers tasks whose cache is still resident.
- TTL per tool uses a blend of p75 and p90 to avoid over-pinning long tools
  (run_tests p90=84s is far above p75=40s; over-pinning blocks memory).
- On arrival, protect only if cache is still held; otherwise leave as is.
- Scale TTL by current memory pressure: under pressure, shorten TTLs.
"""

PARAMS = {
    # Per-tool TTL seconds: ~p75-p90 blend, capped at max_ttl.
    'ttl_by_tool': {
        'bash': 4.0,        # p50 0.57, p90 7.9 -> modest
        'edit': 0.13,
        'grep': 0.45,
        'install': 20.0,
        'read_file': 0.12,
        'run_tests': 45.0,  # p75 40; p90 84 would over-pin
    },
    'default_ttl': 3.0,
    'max_ttl': 60.0,
    # Aging: priority = arrival_time + age_w * queue_wait - cache_bonus * has_cache
    'age_weight': 0.0,
    'cache_bonus': 0.0,
    # Memory pressure threshold (fraction of total free).
    'pressure_frac': 0.15,
    'pressure_ttl_scale': 0.5,
}

# KV cache per token for pressure estimate.
KV_PER_TOKEN = 57344


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS['ttl_by_tool'].get(p.last_tool, PARAMS['default_ttl'])
        if ttl <= 0 or ttl > PARAMS['max_ttl']:
            return ('release', 0.0)
        # If memory is tight, shorten TTL so other tasks can fit.
        try:
            free_frac = s.gpu_free_bytes / max(1.0, s.gpu_total_bytes)
        except Exception:
            free_frac = 1.0
        if free_frac < PARAMS['pressure_frac']:
            ttl *= PARAMS['pressure_ttl_scale']
        # Very short tools: don't bother pinning, just release.
        if ttl < 0.2:
            return ('release', 0.0)
        return ('protect', ttl)

    def on_turn_arrival(self, p, s):
        # If cache is gone (evicted), there's nothing to protect.
        if p.kv_bytes <= 0:
            return 'none'
        # Protect only if we're likely to start soon (small queue).
        if s.queue_len <= 4:
            return 'protect'
        return 'release'

    def priority(self, p, s):
        # FCFS by arrival, but let long-waiting tasks age forward.
        wait = s.now - p.arrival_time
        # Bonus for tasks whose cache is already resident (cheap to run).
        cached = 1.0 if p.kv_bytes > 0 else 0.0
        # Prefer tasks that have consumed little service (fairness).
        return p.arrival_time - 0.05 * wait - 0.5 * cached + 0.01 * p.attained_service
```
Diagnostics:
mean JCT 1069.2s vs reference Continuum 170.6s (+526.9%; negative is better)
arrival rate 0.1/s: JCT 312.6s (ref 147.3), p99 1245s (ref 905), queue wait 29.3% of JCT, cache recompute 10.5% of JCT, cache hit rate 0.67, peak memory 100%, forced evictions 0
  cache hit rate by preceding tool: bash=0.77, edit=0.63, grep=0.70, install=0.25, read_file=0.64, run_tests=0.63
arrival rate 0.13/s: JCT 1300.2s (ref 156.2), p99 2782s (ref 910), queue wait 79.1% of JCT, cache recompute 8.1% of JCT, cache hit rate 0.20, peak memory 100%, forced evictions 0
  cache hit rate by preceding tool: bash=0.31, edit=0.15, grep=0.22, install=0.00, read_file=0.12, run_tests=0.23
arrival rate 0.16/s: JCT 1594.7s (ref 208.1), p99 3121s (ref 948), queue wait 82.6% of JCT, cache recompute 6.9% of JCT, cache hit rate 0.16, peak memory 100%, forced evictions 0
  cache hit rate by preceding tool: bash=0.26, edit=0.11, grep=0.19, install=0.00, read_file=0.09, run_tests=0.19

## Your answer
1. Diagnosis: the most important reasons the search failed, ranked, each tied to specific numbers above.
2. Proposed changes: up to 5 concrete changes to the search procedure or the evaluation rules (not to the policy), ranked by
   expected impact. For each: what exactly to change, and what you expect to observe if you are right.
Be specific and brief (under 500 words in total).