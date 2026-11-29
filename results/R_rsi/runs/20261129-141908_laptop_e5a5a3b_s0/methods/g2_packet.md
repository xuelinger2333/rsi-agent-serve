You are the outer loop of an automated system that improves a scheduling policy for an LLM inference server.
An inner LLM edits the policy code. You do NOT edit the policy. Your job is to read the record of the last round of
searches and change the SEARCH METHOD, so that the next round, with the same limit on inner LLM calls, ends with a
faster policy.

## What the inner LLM is told (its system prompt, verbatim)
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

Engine facts: KV cache costs 57344 bytes per token; the KV budget is 5.9 GB (about 111154 tokens).
The engine works in steps (measured on the real GPU). Prefill runs at about 4881 tokens/s and is
first-come-first-served between requests, at most 2048 tokens per step. While ANY request is prefilling,
every decoding request emits only one token per step, and a step carrying a full prefill chunk takes about
0.40 s: recomputing one evicted context of 8000 tokens stalls all running requests for about 1.8 s.
With no prefill in progress each request decodes at about 50 tok/s alone and 37 tok/s with 16 running; decode slows
only mildly as more requests run together. At most 32 requests run at once.
A pinned cache blocks memory: over-protecting makes other requests wait; under-protecting causes recomputation.

Tool durations observed in the training workload (seconds):
  tool        n     p50     p75     p90     p99
  bash        172    0.57    1.02    7.89   25.32
  edit        149    0.10    0.13    0.17    0.25
  grep        146    0.27    0.39    0.60    1.34
  install       2   29.23   29.23   29.23   29.23
  read_file   256    0.08    0.10    0.14    0.23
  run_tests   141   16.82   40.05   84.47  241.21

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

Change the decision logic, not just constants,
when the feedback suggests a structural weakness.
>>>

## The search method
The search method is a JSON object with exactly these fields:
  start             "fitted" or "tuned": the policy the search starts from. "fitted" is the reference Continuum policy
                    (per-tool ttl fitted offline). "tuned" is the same policy after 100 trials of numeric Bayesian
                    optimisation of its 5 parameters (uses simulator time only, no inner LLM calls).
  guidance          free text, at most 1500 characters, appended to the inner LLM's system prompt. Use it to steer what
                    kind of changes the inner LLM tries. Empty string for none.
  temperature       0.2 to 1.2: sampling temperature of the inner LLM.
  parallel          1 to 8: children generated from the same parent in one round (they all see the same prompt).
  history_len       0 to 20: how many recent attempts (one line each: change -> result) are shown to the inner LLM.
  max_change_lines  3 to 40: the size limit stated in the instruction ("alter at most about N lines").
  patience          8 to 40: stop after this many consecutive candidates without a gain of at least 0.1%.
Fixed, you cannot change these: at most 40 inner LLM calls per search; every round starts from the best valid
policy found so far, asks for ONE change as a search/replace patch, and keeps a child only if it is valid and faster;
the scoring rules, the simulator and the workloads.

## Method in use (g1)
{
 "start": "tuned",
 "guidance": "Start from the tuned policy (it already beats most found policies). Focus edits on priority() and on per-program tool_history-based TTL caps in on_turn_complete; these gave the accepted gains. HARD RULES: priority() must return a single float (never a tuple, never a list) — tuple returns are invalid and waste calls. Do NOT change on_turn_arrival to 'release' or make queued pins conditional on memory/queue length; every such edit caused p99/starvation INVALID. Do NOT shorten run_tests/install TTLs globally or release long-tool caches under pressure; those also caused INVALID. Prefer small, additive, bounded changes (a bias term, a cap multiplier, a tie-break offset) over restructuring. One change per patch.",
 "temperature": 0.6,
 "parallel": 4,
 "history_len": 12,
 "max_change_lines": 8,
 "patience": 20
}

## Results of the method in use
One search per seed. All percentages are mean task completion time relative to the reference Continuum policy on the
search workload; negative is faster. "numeric tuning alone" is the "tuned" start policy, shown for comparison.
| seed | start policy | best found | numeric tuning alone | inner calls used | stopped by | accepted | valid | patch failed | last gain at call |
|---|---|---|---|---|---|---|---|---|---|
| 0 | -12.0% | -12.5% | -12.0% | 32 | patience | 5 | 32 | 0 | 27 |
| 1 | -8.1% | -12.8% | -8.1% | 40 | calls | 6 | 40 | 0 | 33 |
| 2 | -14.3% | -20.8% | -14.3% | 40 | calls | 6 | 39 | 0 | 37 |
Mean of "best found" over seeds: -15.3%

## Every attempt of the inner LLM in these searches
Seed 0:
  1. In priority(), subtract a small bounded bias for programs whose last tool was long (run_tests/install) so they re-enter decode sooner, while -> +0.4% vs parent
  2. Cap run_tests TTL by the program's observed run_tests history (max seen duration × small multiplier) so long run_tests caches aren't held be -> -0.2% vs parent ACCEPTED
  3. In priority(), add a small tie-break offset that favors programs whose last tool was short (already-likely-to-return), so short-tool tasks g -> +0.2% vs parent
  4. In priority(), subtract a small bounded bias from arrival_time for programs with a long-running last tool (run_tests/install) so they re-ent -> +0.0% vs parent
  5. In priority(), add a small bounded bias favoring programs with more turns finished (longer-running tasks) so they aren't stuck behind fresh  -> +0.7% vs parent
  6. In priority(), add a small bounded bias that favors programs with higher turn_index (further along, so finishing them sooner reduces mean co -> +1.4% vs parent
  7. In priority(), subtract a small bounded bias for programs that have already completed at least one turn (turn_index>=1) so re-entering tasks -> +0.6% vs parent
  8. In priority(), subtract a small bounded bias for programs whose last tool was edit/read_file (short, near-certain return) so they re-enter d -> +1.2% vs parent
  9. In on_turn_complete, cap bash TTL by the program's observed bash history (max seen × small multiplier) so long bash caches aren't held beyon -> +5.4% vs parent
  10. In priority(), add a small bounded bias that favors programs whose last tool was bash (medium duration, high return probability), so they re -> +0.5% vs parent
  11. In priority(), add a small bounded bias that favors programs with large context_tokens (heavier to recompute if evicted) so they re-enter de -> -0.0% vs parent ACCEPTED
  12. In priority(), add a small bounded tie-break offset that favors programs with larger context_tokens (more costly to recompute), so they re-e -> -0.3% vs parent ACCEPTED
  13. In priority(), add a small bounded bias favoring programs with smaller context_tokens (cheap to prefill if evicted, so let them in sooner) t -> +0.3% vs parent
  14. In priority(), add a small bounded bias favoring programs with fewer completed turns (fresh tasks) so their first turn starts sooner, reduci -> +0.6% vs parent
  15. Extend the tool_history-based TTL cap to install (like run_tests) so install caches aren't held beyond observed durations, using a slightly  -> +0.0% vs parent
  16. In on_turn_complete, cap bash TTL by the program's observed bash history (max seen × 1.5 + 2.0), mirroring the run_tests cap, so long bash c -> +5.0% vs parent
  17. In on_turn_complete, cap grep TTL by the program's observed grep history (max seen × 1.5 + 2.0), mirroring the run_tests cap, so long grep c -> +0.0% vs parent
  18. In priority(), add a small bounded tie-break offset favoring programs with fewer turns finished (fresh tasks) so their first turn starts soo -> +0.3% vs parent
  19. Add a small bounded tie-break offset in priority() favoring programs with larger kv_bytes (cache still resident, so starting them avoids a f -> -0.0% vs parent ACCEPTED
  20. In priority(), add a small bounded tie-break offset that favors programs with a larger turn_index (further along) so they finish sooner, kee -> +1.5% vs parent
  21. In priority(), add a small bounded tie-break offset favoring programs whose last tool was run_tests (long tool, cache likely still pinned/re -> +1.0% vs parent
  22. In priority(), add a small bounded tie-break offset favoring programs whose last tool was run_tests (long tool, high recompute cost if evict -> +1.0% vs parent
  23. In priority(), add a small bounded bias that favors programs whose last tool was run_tests (long tool, high recompute cost and low hit rate) -> +1.4% vs parent
  24. Add a small bounded tie-break offset in priority() favoring programs currently running (num_running context) is not available per-program, s -> +0.0% vs parent
  25. In priority(), add a small bounded tie-break offset favoring programs whose last tool was read_file/edit (very short tools, cache almost cer -> +1.5% vs parent
  26. In priority(), scale the context-token bonus by turn_index so later turns (more sunk prefill cost) get a slightly stronger small-context pre -> +0.0% vs parent
  27. In priority(), add a small bounded tie-break offset favoring programs with larger kv_bytes (resident cache) to reduce prefill stalls, keepin -> -0.0% vs parent ACCEPTED
  28. In priority(), add a small bounded tie-break offset favoring programs with larger kv_bytes (cache resident) to avoid re-prefill on re-entry. -> +0.0% vs parent
  29. In on_turn_complete, cap bash TTL by the program's observed bash history (max seen × 1.5 + 2.0), mirroring the run_tests cap, so long bash c -> +5.3% vs parent
  30. In priority(), add a small bounded tie-break offset favoring programs with a larger attained_service (sunk GPU work) so they finish sooner,  -> +0.0% vs parent
  31. In on_turn_complete, cap bash TTL by the program's observed bash history (max seen × 1.5 + 2.0), mirroring the run_tests cap, so long bash c -> +5.3% vs parent
  32. In priority(), add a small bounded tie-break offset favoring programs whose last tool was bash (medium-length tool with high hit rate) so th -> +0.0% vs parent
Seed 1:
  1. In priority(), add a small bounded bias that favors programs whose next tool is likely short (based on the just-finished tool in tool_histor -> -0.3% vs parent ACCEPTED
  2. In priority(), add a small bounded bias that favors requests whose last tool was long (run_tests/install/bash), since their caches are most  -> +0.2% vs parent
  3. Make priority() break arrival-time ties by turn_index (FCFS, then earlier-progressing tasks first) by adding a tiny bounded offset derived f -> +0.0% vs parent
  4. In priority(), add a small bounded bias that favors programs whose next tool is likely long (run_tests/install), derived from tool_history,  -> +1.6% vs parent
  5. In priority(), add a small bounded bias that favors programs with high attained_service (fairness/sharing), reducing mean JCT under load. -> -0.3% vs parent ACCEPTED
  6. In priority(), scale the existing bias by a small factor derived from attained_service so that programs that have already used more GPU time -> -0.1% vs parent
  7. In priority(), add a tiny bounded offset that favors programs with more turns completed (turn_index), to gently prioritize tasks closer to f -> +0.0% vs parent
  8. In priority(), add a small bounded bias derived from turn_index that favors programs with more completed turns, so long-running tasks finish -> +0.0% vs parent
  9. Cap the per-program TTL for run_tests using tool_history: if the program has previously seen a run_tests that finished quickly, shorten the  -> +1.4% vs parent
  10. In on_turn_complete, cap the per-program TTL for run_tests based on how many run_tests calls the program has already made (later retries get -> +3.1% vs parent
  11. In on_turn_complete, cap the run_tests TTL by a per-program multiplier derived from tool_history (recent run_tests durations), so programs w -> -2.9% vs parent ACCEPTED
  12. Cap per-program TTL for run_tests using the program's observed run_tests history (max of seen durations) so long-running test caches aren't  -> -0.5% vs parent
  13. In the run_tests TTL cap, use a slightly larger multiplier (3.5 instead of 3.0) so programs with long observed run_tests keep their caches a -> -1.2% vs parent ACCEPTED
  14. In on_turn_complete, cap the run_tests TTL by the program's minimum observed run_tests duration (fast-test programs release sooner), bounded -> +3.9% vs parent
  15. In on_turn_complete, extend the existing run_tests history cap to also apply to bash (the long-tailed tool), using the same avg*3.0 formula  -> +2.7% vs parent
  16. In on_turn_complete, cap the run_tests TTL by a per-program multiplier derived from the median of recent run_tests durations (robust to outl -> +0.6% vs parent
  17. In priority(), add a small bounded bias that favors programs whose most recent completed tool was a long-duration one (run_tests/install), s -> +0.1% vs parent
  18. In priority(), remove the bias penalty for run_tests/install (set to 0) so long-tool programs aren't deprioritized, since their caches are a -> +0.1% vs parent
  19. In on_turn_complete, when the run_tests history cap is applied, also floor the cap at the program's minimum observed run_tests duration (so  -> +0.0% vs parent
  20. In priority(), replace the fixed ±2.0 tool bias with a smaller magnitude (±1.0) to reduce priority churn while keeping the direction of favo -> +0.4% vs parent
  21. In priority(), add a small bounded bonus for programs with high attained_service (already-run-long tasks) so they finish sooner and free mem -> +0.0% vs parent
  22. In priority(), replace the fixed ±2.0 tool bias with a continuous bias scaled by the last tool's actual duration (short tools favored more,  -> +0.1% vs parent
  23. In priority(), add a small bounded fairness bonus scaled by queue wait time so long-waiting programs get a mild boost, preventing starvation -> -0.0% vs parent ACCEPTED
  24. Add a small bounded bonus in priority() for programs with high attained_service to reduce long-wait tail without reordering short-tool progr -> +0.0% vs parent
  25. In on_turn_complete, apply the existing run_tests history cap to install as well (long-tailed tool), using the same avg*3.5 formula with an  -> +0.0% vs parent
  26. In priority(), add a small bounded bonus for programs whose last tool was run_tests with a short observed duration (fast-test programs), so  -> +0.0% vs parent
  27. In priority(), add a small bounded bonus for programs with a short context (fewer tokens) so cheaper-to-admit requests are favored, reducing -> +0.0% vs parent
  28. In priority(), add a small bounded bonus for programs with a short last-tool duration (fast tools) to nudge them ahead, scaled by the actual -> +0.2% vs parent
  29. In on_turn_complete, apply the run_tests history cap to the program's most recent run_tests duration as well, using a tighter multiplier (av -> +5.2% vs parent
  30. In on_turn_complete, cap bash TTL using the program's observed bash durations (avg*3.5, floored at 0.57s) so long-tail bash waits don't hold -> +1.2% vs parent
  31. In on_turn_complete, apply the existing run_tests history cap (avg*3.5, floored at 16.82) to bash as well, since bash has a long tail (p90 7 -> +1.2% vs parent
  32. In priority(), add a small bounded bonus for programs whose average observed run_tests duration is short, so fast-test programs re-enter soo -> +0.0% vs parent
  33. In priority(), add a small bounded bonus for programs with a short average observed bash duration so fast-bash programs re-enter sooner. -> -0.6% vs parent ACCEPTED
  34. In priority(), add a small bounded bonus for programs whose last tool was bash with a short observed duration (fast-bash programs), so they  -> +0.0% vs parent
  35. In priority(), add a small bounded bonus for programs whose last tool was run_tests and whose observed run_tests duration is long (slow-test -> +0.0% vs parent
  36. In priority(), add a tiny bounded bonus for programs whose last tool was run_tests with a long observed average duration, so slow-test progr -> +0.0% vs parent
  37. In priority(), give a small bounded bonus to programs with a long average observed bash duration (slow-bash programs), so they re-enter soon -> +3.3% vs parent
  38. In priority(), add a small bounded bonus for programs with a long average observed bash duration (slow-bash programs) so they re-enter soone -> +3.3% vs parent
  39. In priority(), add a small bounded bonus for programs with a long average observed bash duration (slow-bash programs) so they re-enter soone -> +3.3% vs parent
  40. In priority(), add a small bounded bonus for programs with a long observed average bash duration (slow-bash programs), so they re-enter soon -> +3.3% vs parent
Seed 2:
  1. In priority(), add a small bias that slightly favors programs whose last tool was long (run_tests/install) so their caches don't sit queued  -> +3.1% vs parent
  2. Cap per-program run_tests/install TTL using tool_history evidence so long-tool caches that already survived their observed duration get a sh -> -2.0% vs parent ACCEPTED
  3. In priority(), add a small bounded bias that lets a queued request whose context is already resident (kv_bytes > 0) go slightly ahead of a r -> +2.2% vs parent
  4. Add a small attained-service bias to priority() so programs with less GPU time get a slight tie-break advantage, keeping ordering essentiall -> +0.7% vs parent
  5. In priority(), break ties among equal arrival_time by preferring requests whose KV cache is already resident (kv_bytes > 0) as a tiny bounde -> +0.0% vs parent
  6. In on_turn_complete, cap the per-program TTL for run_tests/install using the max observed duration instead of the mean, so a single long run -> +3.8% vs parent
  7. In priority(), add a small bounded bias that favors programs with a larger context (more tokens to recompute if evicted) so big-context requ -> +0.8% vs parent
  8. In priority(), add a small bounded bias that slightly favors queued requests whose full context fits in current free memory plus their own r -> +0.0% vs parent
  9. In on_turn_complete, for run_tests/install, also cap TTL by the 90th-percentile-like estimate using max of mean and a modest multiple of the -> +0.9% vs parent
  10. In on_turn_complete, for run_tests/install use the median of observed durations (via statistics.median) instead of the mean, so a single out -> did not run INVALID (policy_error: on_turn_complete raised NameError: name 'statistics' is not defined)
  11. In priority(), add a small bounded bias favoring programs whose last tool was short (edit/read_file/grep) so their cheap-to-recompute-but-qu -> +0.0% vs parent
  12. In on_turn_complete, cap the run_tests/install TTL using the max observed duration only when the observed max is below the global mean-based -> +1.2% vs parent
  13. In on_turn_complete, cap run_tests/install TTL using the median of observed durations (importing statistics) instead of the mean, so a singl -> +2.4% vs parent
  14. In on_turn_complete, use the max of the per-program mean-based cap and a lower floor so run_tests/install caches aren't cut too aggressively -> +3.4% vs parent
  15. In on_turn_complete, for run_tests/install, use the minimum of the observed durations (instead of the mean) when computing the history-based -> -2.6% vs parent ACCEPTED
  16. In priority(), add a small bounded bias that favors queued requests whose last tool was run_tests/install and whose context is already resid -> +0.0% vs parent
  17. In priority(), add a small bounded bias favoring requests whose last tool was run_tests/install and whose KV cache has been evicted (kv_byte -> -2.2% vs parent ACCEPTED
  18. In on_turn_complete, for run_tests/install use the minimum of the observed durations and the mean-based cap (i.e. cap by min(seen) scaled up -> -0.8% vs parent
  19. In on_turn_complete, for run_tests/install, also cap the history-based TTL by the largest observed duration plus a small margin, so a progra -> -1.8% vs parent
  20. In on_turn_complete, for run_tests/install, use the minimum of the observed durations (instead of the mean) when computing the history-based -> +5.2% vs parent
  21. In on_turn_complete, for run_tests/install, use the minimum of the observed durations and the mean-based cap (cap by min(seen) scaled up mod -> +1.5% vs parent
  22. In on_turn_complete, for run_tests/install use the minimum of the observed durations scaled up modestly (min(seen)*2.0+5.0) combined with th -> +0.0% vs parent
  23. In priority(), add a small bounded bias favoring queued requests whose last tool was bash (which has a long p90/p99 tail) so their caches, w -> -0.0% vs parent ACCEPTED
  24. In priority(), add a small bounded bias favoring programs with many completed turns (deeper pipelines) to reduce head-of-line blocking of lo -> +0.3% vs parent
  25. In priority(), add a small bounded bias favoring queued requests whose last tool was grep (short p50 but a tail up to ~1.3s) and whose cache -> +0.0% vs parent
  26. In priority(), add a small bounded bias favoring queued requests whose last tool was grep (short p50 but with a tail) when their cache was e -> +0.0% vs parent
  27. In priority(), add a small bounded bias favoring queued requests whose last tool was grep or edit (short tools) so their caches, when evicte -> +0.0% vs parent
  28. In priority(), add a small bounded bias favoring queued requests whose last tool was grep (short tail, cheap to recompute) so they yield to  -> +0.0% vs parent
  29. In priority(), add a small bounded bias favoring queued requests whose last tool was read_file or edit (the shortest tools) and whose cache  -> +0.0% vs parent
  30. In on_turn_complete, for run_tests/install also cap the history-based TTL by the largest observed duration plus a small margin, so a program -> +1.6% vs parent
  31. In priority(), add a small bounded bias favoring queued requests whose last tool was read_file or edit (very short tools) and whose cache wa -> +0.0% vs parent
  32. In priority(), add a small bounded bias favoring queued requests whose last tool was read_file or edit (very short tools) so their caches, w -> +0.0% vs parent
  33. In on_turn_complete, when run_tests/install has many observed durations, cap TTL by a robust upper quantile (max of seen) scaled modestly so -> +5.7% vs parent
  34. In priority(), add a small bounded bias favoring queued requests whose last tool was bash and whose cache was evicted, so their long-tail to -> +0.2% vs parent
  35. In priority(), add a small bounded bias favoring queued requests whose last tool was run_tests or install and whose cache was evicted, so th -> -0.6% vs parent ACCEPTED
  36. In priority(), add a small bounded bias favoring queued requests whose last tool was bash or run_tests and whose cache was evicted, so their -> -0.6% vs parent
  37. In priority(), add a small bounded bias favoring queued requests whose last tool was run_tests or install and whose cache is evicted, scaled -> -0.4% vs parent ACCEPTED
  38. In priority(), add a small bounded bias favoring queued requests whose last tool was bash or run_tests and whose cache is still resident (kv -> +0.0% vs parent
  39. In priority(), add a small bounded bias favoring queued requests whose last tool was bash or run_tests/install and whose cache is evicted (e -> -0.0% vs parent
  40. In priority(), add a small bounded bias favoring queued requests whose last tool was bash (long tail up to 25s) even when their cache is sti -> +0.0% vs parent

## Methods tried before
- g0: method {"start": "fitted", "guidance": "", "temperature": 0.8, "parallel": 4, "history_len": 8, "max_change_lines": 10, "patience": 16} -> best found, mean over seeds -8.6% (per seed: -10.5%, -7.8%, -7.3%) [kept]

## Your answer
Reply with ONE JSON object and nothing else:
{"diagnosis": "<why the searches ended where they did, tied to the numbers above, at most 120 words>",
 "method": {"start": ..., "guidance": ..., "temperature": ..., "parallel": ..., "history_len": ..., "max_change_lines": ..., "patience": ...},
 "expect": "<one sentence: what you expect to observe next round if you are right>"}