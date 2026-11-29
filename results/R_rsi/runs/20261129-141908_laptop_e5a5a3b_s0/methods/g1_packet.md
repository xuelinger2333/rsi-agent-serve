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

## Method in use (g0)
{
 "start": "fitted",
 "guidance": "",
 "temperature": 0.8,
 "parallel": 4,
 "history_len": 8,
 "max_change_lines": 10,
 "patience": 16
}

## Results of the method in use
One search per seed. All percentages are mean task completion time relative to the reference Continuum policy on the
search workload; negative is faster. "numeric tuning alone" is the "tuned" start policy, shown for comparison.
| seed | start policy | best found | numeric tuning alone | inner calls used | stopped by | accepted | valid | patch failed | last gain at call |
|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.0% | -10.5% | -12.0% | 40 | calls | 5 | 34 | 0 | 38 |
| 1 | +0.0% | -7.8% | -8.1% | 40 | calls | 11 | 33 | 0 | 39 |
| 2 | +0.0% | -7.3% | -14.3% | 40 | calls | 6 | 34 | 0 | 33 |
Mean of "best found" over seeds: -8.6%

## Every attempt of the inner LLM in these searches
Seed 0:
  1. For long tools (run_tests, install, bash tail), don't pin at full predicted duration; instead protect only briefly and rely on release, sinc -> -0.4% vs parent ACCEPTED
  2. Use a shorter TTL for run_tests (the eviction-prone long tool) so its cache doesn't pin memory during long tests, freeing space for other re -> +4.8% vs parent
  3. For long-running tools (predicted duration above a threshold) whose TTL would expire before the tool returns, release the cache immediately  -> +0.0% vs parent
  4. Cap the protection TTL for run_tests (and any long tool) at a shorter value so long-running test tools don't pin memory for their full p90/p -> +0.0% vs parent
  5. Under memory pressure, instead of releasing long-tool caches entirely, protect them only briefly (a small fraction of the TTL) so they stay  -> -0.1% vs parent ACCEPTED
  6. Protect caches on turn arrival only when the cache is still resident and memory is not too tight, so queued requests don't pin freed-but-abs -> +93.5% vs parent INVALID (tail: mean p99 1715s vs ref 1086s; starvation: mean max wait 1016s vs ref 438s)
  7. When memory is tight and the tool is long, release instead of pinning; but when memory is plentiful, pin the full predicted ttl even for lon -> +0.0% vs parent
  8. Pin caches on turn arrival only when memory is not tight, since protecting every queued cache at peak memory forces eviction of other progra -> +93.5% vs parent INVALID (tail: mean p99 1715s vs ref 1086s; starvation: mean max wait 1016s vs ref 438s)
  9. At high arrival rates (queue non-empty), classify tool TTL by predicted duration: pin short tools fully, but for long tools (run_tests/insta -> -0.2% vs parent ACCEPTED
  10. Under memory pressure, scale the long-tool pin cap by how tight memory is (free/total), so at the full-pressure limit long-tool caches get o -> +0.4% vs parent
  11. Under memory pressure, scale the pin cap down further for long tools (use a smaller cap) so long tools release memory sooner, while keeping  -> +0.9% vs parent
  12. When a long tool cache is pinned at only the pin_cap under pressure, extend the pin slightly toward the p50 of the tool (using tool_history) -> +0.0% vs parent
  13. When memory is tight and the tool is long (ttl > pin_cap), instead of pinning briefly, release the cache entirely so long-tool caches don't  -> +0.9% vs parent
  14. When a long-tool cache is pinned at only the pin_cap under pressure, extend the pin slightly toward the p50 of the tool (using tool_history) -> +0.0% vs parent
  15. When a long tool's cache is pinned only at pin_cap under pressure, also release (rather than full-pin) short tools whose predicted ttl excee -> +0.0% vs parent
  16. Under pressure, scale the long-tool pin cap upward when memory is relatively free (inverse of a failed tightening attempt), so caches get a  -> +0.0% vs parent
  17. In priority(), break arrival_time ties by favoring requests whose cache is still resident (kv_bytes > 0), so already-cached contexts run fir -> did not run INVALID (policy_error: priority returned non-numeric value (3.894533648852243, 1))
  18. Raise the pin cap for long tools when the queue is backed up but memory is not yet pressured, so run_tests/install caches survive moderate w -> +0.1% vs parent
  19. When a long tool cache is pinned at only pin_cap under pressure, extend the pin toward the tool's observed p50 from tool_history if availabl -> +0.0% vs parent
  20. When memory is tight and the tool is long (ttl > pin_cap), release the cache instead of pinning briefly, so long-tool caches don't hold memo -> +0.3% vs parent
  21. In priority(), break arrival_time ties by favoring requests whose cache is still resident (kv_bytes > 0), returning a scalar tuple-free nume -> -2.3% vs parent ACCEPTED
  22. In priority(), when arrival_time ties, prefer requests whose cache is still resident (kv_bytes > 0) by returning a tuple (arrival_time, 0 if -> did not run INVALID (policy_error: priority returned non-numeric value (3.894533648852243, 1))
  23. In priority(), break arrival_time ties by favoring requests whose cache is still resident (kv_bytes > 0), returning a numeric tuple instead  -> did not run INVALID (policy_error: priority returned non-numeric value (3.894533648852243, 1))
  24. In priority(), when a request's cache is still resident, pull its effective arrival time slightly earlier (a small bonus) instead of returni -> +0.2% vs parent
  25. Make the cached-first tie-break actually effective by pulling cached requests' priority slightly earlier (scaled bonus), so resident context -> +2.6% vs parent
  26. In priority(), give resident-cache requests a small arrival-time bonus (subtract a fraction of the mean inter-arrival, e.g. 1.0s) so cached  -> +0.0% vs parent
  27. In on_turn_arrival, only pin when the queue is short so queued arrivals don't hold memory during backlogs, otherwise leave as is. -> +37.5% vs parent INVALID (tail: mean p99 1371s vs ref 1086s)
  28. In priority(), give a small bonus to requests whose cache is still resident by subtracting a fixed offset from arrival_time (keeping a singl -> +0.0% vs parent
  29. In on_turn_complete, scale the pin TTL for long tools by memory pressure (shrink toward pin_cap as free bytes fall), so long-tool pins don't -> +0.0% vs parent
  30. In on_turn_complete, scale the pin cap down as memory pressure grows (interpolate pin_cap between a generous value when memory is free and a -> +1.5% vs parent
  31. In on_turn_complete, when the queue is backed up, pin long tools only briefly (pin_cap) regardless of memory pressure, so queued work is not -> +0.0% vs parent
  32. In on_turn_complete, scale the pin duration for long-duration tools (run_tests/install) down further under queue backlog so their pinned mem -> +0.0% vs parent
  33. In priority(), replace the all-or-nothing cached-first tie-break with a graded small bonus proportional to how much cache is resident, so pa -> +4.3% vs parent
  34. In priority(), boost cached requests by a fixed fraction of their own attained_service so long-running cached tasks aren't starved by fresh  -> +0.2% vs parent
  35. Replace the coarse 1e9 cached-first tie-break with a proper two-tier key that puts resident-cache requests ahead by a bounded margin (mean i -> +0.0% vs parent
  36. In priority(), replace the coarse cached/resident binary bonus with a small arrival-time offset that only applies when the request's cache i -> +2.4% vs parent
  37. In `on_turn_complete`, when a long tool (run_tests/install) is released under pressure, use "release" instead of a short pin so the LRU keep -> +0.0% vs parent
  38. In on_turn_complete, give short tools (read_file/edit/grep) a slightly longer pin so they survive under memory pressure, while long tools ke -> -7.8% vs parent ACCEPTED
  39. In priority(), give a modest cached-first bonus smaller than the current 1e9 so that cache-resident requests get preference but not absolute -> +3.9% vs parent
  40. In priority(), make the cached-first bonus depend on how long the cache has been resident (ttl left unknown), instead give resident-cache re -> +0.8% vs parent
Seed 1:
  1. When a turn arrives, return "release" instead of "protect" so queued requests' caches are evictable (they were pinned while queued, blocking -> +245.8% vs parent INVALID (tail: mean p99 1966s vs ref 990s; starvation: mean max wait 1196s vs ref 204s)
  2. Replace FCFS-by-arrival priority with a shortest-remaining-work style priority that boosts programs whose last tool was short (likely near c -> -0.8% vs parent ACCEPTED
  3. Give run_tests (the dominant recompute source: hit rate drops to 0.37 while others stay >0.95) a ttl longer than its p99 and bump bash, sinc -> +48.2% vs parent INVALID (starvation: mean max wait 454s vs ref 204s)
  4. Make priority prefer programs whose cache is already resident (kv_bytes>0) so requests that would fit without eviction run first, reducing f -> did not run INVALID (policy_error: priority returned non-numeric value (1, 3.7620298345348995))
  5. Make the arrival pin conditional — keep "protect" only when the program's cache is resident and its predicted tool duration is short, so lon -> +1.4% vs parent
  6. Cap the run_tests TTL at a moderate value (40s, its p75) instead of 84s so long-pinned caches from run_tests don't block memory and starve o -> +22.5% vs parent INVALID (starvation: mean max wait 749s vs ref 204s)
  7. Cap the run_tests TTL at a moderate value near its p75 instead of p99, so the dominant recompute source keeps its cache through typical tool -> +24.3% vs parent INVALID (starvation: mean max wait 628s vs ref 204s)
  8. Make priority value programs whose cache is already resident (kv_bytes>0) slightly lower so they run first without eviction, but keep the FC -> +0.3% vs parent
  9. In priority, add a small penalty for programs whose last tool is a long-running one (run_tests/install) so they don't hog the queue head aft -> -0.3% vs parent ACCEPTED
  10. In `priority`, make the arrival-time fairness term stronger and the attained-service penalty larger so long-waiting tasks get promoted (fixe -> +0.2% vs parent
  11. In `priority`, drop the `attained_service` penalty (which pushes long-running programs to the back) and instead boost programs whose last to -> -0.1% vs parent
  12. Only protect on turn arrival when the predicted remaining tool wait is short, so long-tool caches stay evictable instead of pinning memory. -> +2.3% vs parent
  13. Replace the priority function's SRW-style terms with a cache-aware term that favors programs whose cache is resident and whose last tool was -> +1.6% vs parent
  14. Base the protection TTL on the program's own observed tool latency history (p50 of that tool for this program) scaled up, instead of a fixed -> +0.4% vs parent
  15. In `priority`, replace the coarse long-tool penalty with a graduated penalty based on the last tool's expected duration so mid-length tools  -> -0.1% vs parent ACCEPTED
  16. Use a sublinear scaling of the run_tests TTL (capped lower) only when memory is under pressure, keeping the long pin when there is free memo -> +0.0% vs parent
  17. In `priority`, replace the linear `pen` penalty with a graduated penalty that also boosts programs whose cache is currently resident (`kv_by -> +0.7% vs parent
  18. Cap the predicted tool TTL by the program's own observed p90 tool latency history (when available) so agents with unusual tool behavior don' -> -0.3% vs parent ACCEPTED
  19. In `on_turn_arrival`, only pin the cache while queued if the tool that just finished was short (predicted wait already over), otherwise rele -> +1.0% vs parent
  20. Raise the run_tests TTL above the p90 so the long tail of run_tests caches survives, since run_tests is the only tool with a poor hit rate a -> +0.0% vs parent
  21. Penalize queued requests whose cache was evicted (kv_bytes == 0) so resident-cache programs run first and recomputation cost is avoided, whi -> +1.2% vs parent
  22. In `priority`, replace the flat `arrival_time * 0.05` fairness term with a term that grows only after a program has waited a meaningful time -> +16.0% vs parent
  23. In `on_turn_complete`, scale the run_tests TTL down smoothly when the program's own history shows that this particular agent's run_tests cal -> +0.0% vs parent
  24. In `on_turn_complete`, when the tool is long (run_tests/install) and memory is under pressure (free bytes below ~15% of total), cap the pin  -> +31.9% vs parent INVALID (tail: mean p99 1285s vs ref 990s; starvation: mean max wait 757s vs ref 204s)
  25. In `priority`, replace the flat FCFS term `p.arrival_time * 0.05` with a service-fairness term that uses `attained_service` relative to turn -> -0.6% vs parent ACCEPTED
  26. In `on_turn_arrival`, protect only the cache if the just-finished tool was short (likely already back), and for long tools still protect but -> +34.5% vs parent INVALID (tail: mean p99 1243s vs ref 990s; starvation: mean max wait 586s vs ref 204s)
  27. In `priority`, drop the `attained_service` term (it penalizes long-running, memory-heavy programs and pushes them behind, delaying their com -> -1.6% vs parent ACCEPTED
  28. In `on_turn_complete`, when the program's own history for the tool is non-empty, cap the TTL by 2.5x the program's observed max (instead of  -> -3.8% vs parent ACCEPTED
  29. In `priority`, weight the arrival-time term by each program's last tool duration so that programs returning from long tools (which were pinn -> +0.6% vs parent
  30. In `priority`, replace the flat `arrival_time * 0.05` FCFS term with a queue-wait-aware term that only adds fairness weight once a program h -> +3.6% vs parent
  31. In `priority`, replace the flat `arrival_time * 0.05` FCFS term with a queue-wait term based on `s.now - p.enqueue_time` so long-waiting pro -> +2.9% vs parent
  32. In `priority`, cap the per-tool penalty so a long run_tests/install history doesn't push a program too far back, and use a slightly larger F -> -0.8% vs parent ACCEPTED
  33. In `on_turn_complete`, cap the per-program history TTL by an absolute floor so short-tool programs (bash/grep/edit/read_file) with a single  -> -0.7% vs parent ACCEPTED
  34. In `on_turn_complete`, scale the ttl cap from own history by a factor that grows with the number of observed samples of that tool (so single -> +2.5% vs parent
  35. In `on_turn_complete`, cap the TTL by 2.5x the program's observed max only for long-tail tools (run_tests/install), keeping the full global  -> -1.9% vs parent ACCEPTED
  36. In `priority`, raise the FCFS arrival weight slightly (0.05 → 0.06) to counter the p99 tail growing under load at 0.09/s while keeping the p -> -0.6% vs parent
  37. In `priority`, replace the additive per-tool penalty with a multiplicative delay factor on the service term so programs coming back from lon -> +1.0% vs parent
  38. In `on_turn_complete`, lower the pinned TTL for `run_tests` when the program's own history shows it usually returns fast (cap by 2.5x median -> +0.5% vs parent
  39. In `priority`, replace the flat per-tool duration penalty with a penalty based on the tool's *predicted remaining* latency only for short to -> -0.2% vs parent ACCEPTED
  40. In `on_turn_complete`, replace the 2.5x-history TTL cap for run_tests/install with a per-program linear extrapolation that grows the cap wit -> +1.9% vs parent
Seed 2:
  1. Give run_tests a shorter TTL (its p50 is 16.8s but p90 is 84s; pinning for the full 84s wastes memory and lowers its hit rate anyway) so lon -> +11.7% vs parent
  2. Make the TTL for run_tests and install depend on context size and memory pressure — shorten run_tests TTL under high memory pressure so its  -> +264.6% vs parent INVALID (tail: mean p99 3110s vs ref 1257s; starvation: mean max wait 2470s vs ref 754s)
  3. Cap run_tests ttl to the p75 (40s) instead of p90 (84s) so long test runs do not pin memory that starves other requests, while keeping short -> +19.1% vs parent
  4. For long-running tools (run_tests, install, bash) whose ttl exceeds a memory-pressure threshold, release instead of protect so waiting reque -> +74.8% vs parent INVALID (tail: mean p99 1779s vs ref 1257s)
  5. Instead of hard-pinning run_tests caches for a fixed 84s TTL, cap its protection time using an estimate from the observed tool history so lo -> +0.0% vs parent
  6. Give run_tests a shorter p75-based TTL (40s) instead of p90 (84s), since its cache hit rate is already low (0.16-0.58) and long pins waste m -> +19.1% vs parent
  7. Make the TTL for `run_tests` scale with the queue length so that under contention long test runs protect for less time, freeing memory for q -> +11.6% vs parent
  8. Give run_tests a shorter TTL (30s, between p50 and p75) since its p50 is 16.8s and longer pins waste memory without improving its low hit ra -> +15.8% vs parent
  9. For the long, highly-variable run_tests tool, use a shorter TTL derived from the observed tool history (p50-ish) instead of the full p90 84s -> -3.1% vs parent ACCEPTED
  10. When a cache arrives back on the queue, only pin it if the remaining TTL would still cover a plausible wait; otherwise leave it evictable so -> +257.5% vs parent INVALID (tail: mean p99 3153s vs ref 1257s; starvation: mean max wait 2482s vs ref 754s)
  11. In `priority`, break ties by attained_service (least-served first) among requests enqueued at the same time, so short tasks behind a long-ru -> +0.0% vs parent
  12. Make run_tests (and install) TTL adaptive: protect for the tool's p50-based estimate, and extend to p90 only when memory is not under pressu -> +1.5% vs parent
  13. When the predicted TTL is very long (run_tests), cap it by the program's remaining context size relative to GPU pressure — but instead, use  -> +0.0% vs parent
  14. In `priority`, add a small fixed bias so that requests whose cache is still resident (kv_bytes > 0) run before those that would need a full  -> -0.1% vs parent ACCEPTED
  15. When memory is under pressure, shorten the run_tests TTL using its observed history median so long test pins don't starve queued requests. -> +11.9% vs parent
  16. When a cache returns on the queue, only pin it if the remaining TTL plausibly covers the expected wait; otherwise leave it evictable so it d -> +204.3% vs parent INVALID (tail: mean p99 2738s vs ref 1257s; starvation: mean max wait 2184s vs ref 754s)
  17. When run_tests returns to the queue, scale its protection TTL down under memory pressure (many queued/running requests) so long test pins do -> +4.8% vs parent
  18. When run_tests finishes, scale its TTL by current GPU pressure (shorter when memory is tight) so long test pins don't block queued requests, -> +9.6% vs parent
  19. When a run_tests cache returns to the queue, pin it only for the remaining time its own history median suggests (capped), rather than the fu -> +0.0% vs parent
  20. In `on_turn_arrival`, when the program's cache is still resident, pin it only if the remaining TTL still covers a plausible wait (a small co -> +0.0% vs parent
  21. In `on_turn_arrival`, keep the cache evictable (release) rather than pinning it while queued when the program is a long-tool returner under  -> +0.0% vs parent
  22. In `priority`, replace the fixed 2.0 recompute bias with a bias proportional to the program's context size (larger contexts cost more to rec -> -0.4% vs parent ACCEPTED
  23. In `priority`, replace the fixed 2.0 recompute bias with a smaller bias that scales with GPU pressure, so under heavy memory pressure cached -> +0.2% vs parent
  24. When a cache returns on the queue, keep it evictable (release) instead of pinning, so queued arrivals never block others' memory while still -> +280.3% vs parent INVALID (tail: mean p99 3185s vs ref 1257s; starvation: mean max wait 2575s vs ref 754s)
  25. In `on_turn_arrival`, when the tool was `run_tests` (long wait), pin the cache only if its remaining ttl still covers a plausible wait; othe -> +20.3% vs parent
  26. In `priority`, reduce the recompute bias for run_tests returners (whose caches are often already evicted) so they don't jump ahead of cached -> -1.5% vs parent ACCEPTED
  27. In `on_turn_complete`, for `run_tests` use the per-program history mean (not median) capped by the tool p90, so heavy-tailed test runs get a -> -3.9% vs parent ACCEPTED
  28. In `priority`, cap the recompute bias so evicted requests don't get unboundedly preferred over cached ones (avoiding the starvation seen whe -> +0.3% vs parent
  29. Make the run_tests TTL floor adaptive: when the program's own observed run_tests mean is high, keep the longer predicted TTL rather than cla -> +0.0% vs parent
  30. In `priority`, replace the fixed arrival-time-plus-bias score with attained-service-weighted fairness (Continuum-style virtual time) so long -> +3.3% vs parent INVALID (tail: mean p99 1723s vs ref 1257s)
  31. In `priority`, when a returned request's cache was evicted and its preceding tool was long (`run_tests`/`install`), scale the recompute bias -> +2.4% vs parent
  32. In `priority`, give requests whose cache was evicted a bias that decreases as their context is larger only up to a moderate cap (context_tok -> +0.0% vs parent
  33. In `priority`, cap the recompute bias at a small constant so evicted requests get only a mild boost instead of an unbounded one that grows w -> -0.0% vs parent ACCEPTED
  34. In `on_turn_complete`, when the tool is `run_tests` and the cache cannot be protected for its likely duration (system is under memory pressu -> +1.0% vs parent
  35. In `priority`, make the recompute bias larger for evicted requests with long contexts (uncapped for very large contexts that are most expens -> +1.0% vs parent
  36. In `on_turn_complete`, for `run_tests`, use the per-program median (robust to outliers) instead of mean, floored at the p50 so short-but-typ -> +3.5% vs parent
  37. In `on_turn_complete`, add an adaptive multiplier for `run_tests` using the program's own observed run_tests mean so programs whose tests ty -> +11.1% vs parent
  38. In `priority`, only apply the recompute bias when the queue is short enough that boosting an evicted request won't delay many cached request -> +0.9% vs parent
  39. For `run_tests`, raise the TTL floor from 20s to 30s so more long tests keep their cache, reducing the low run_tests hit rate under load. -> +0.9% vs parent
  40. In `on_turn_arrival`, when the returned request's cache was evicted and the preceding tool was short, keep it evictable ("release") rather t -> +0.0% vs parent

## Methods tried before
- (none)

## Your answer
Reply with ONE JSON object and nothing else:
{"diagnosis": "<why the searches ended where they did, tied to the numbers above, at most 120 words>",
 "method": {"start": ..., "guidance": ..., "temperature": ..., "parallel": ..., "history_len": ..., "max_change_lines": ..., "patience": ...},
 "expect": "<one sentence: what you expect to observe next round if you are right>"}