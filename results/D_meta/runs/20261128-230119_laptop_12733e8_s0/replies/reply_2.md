## 1. Diagnosis (ranked)

**a) The validity gate is a cliff that kills every structural change.** The reference has ~900s p99 at every rate. Any policy that trades a little throughput for a different fairness order immediately trips the 1.2x p99 rule: 89/92 best_of_n, 94/98 evolve, 97/100 random_search candidates are invalid. The search spends 100 evals and returns the reference unchanged (evolve "improved by 0.4%") because *only* reference-shaped policies survive. Worst offender: all three shown candidates blow p99 to 2800–3800s at rate 0.13/0.16 — yet their *mean* JCT at rate 0.1 is often near-reference. The gate is measuring the wrong failure.

**b) The starvation rule (max wait > 20x mean) is nearly as lethal and mis-specified.** 36 random_search and 36 best_of_n candidates die here. It fires at *low* load (rate 0.1, seed 1001: max wait 111s vs mean 4.3s) where absolute wait is tiny. It punishes any non-FCFS priority, i.e. exactly the structural changes the prompt asks for.

**c) Priority changes are the dominant lever and the dominant failure.** Every candidate that touched `priority` (SRPT, aging, cache-bonus) collapsed hit rate from 0.9+ to 0.1–0.3 at rate ≥0.13 and drove queue wait to ~80% of JCT. The prompt's "change decision logic, not just constants" pushes LLMs straight at priority, but priority is the one thing that must stay near-FCFS to keep caches warm; the useful lever is TTL/pinning. The search never learned this because invalid candidates give no gradient.

**d) No credit for near-misses; TPE only sees 8 valid points.** continuum_tuned had 92 invalid out of 100, so BO fit on 8 points and "improved" −1.4%. The optimizer is starved of signal.

**e) `s.stats` empty + no cross-candidate memory** means each candidate is one-shot; best_of_n writes 100 *independent* policies with no accumulation. Combined with (a)-(d), 100 draws mostly sample the invalid region.

## 2. Proposed changes (ranked)

1. **Replace the hard p99/starvation gate with a soft penalty in the score.** Score = ref_mean_JCT/cand_mean_JCT, multiplied by e.g. `min(1, 1.2*ref_p99/cand_p99)` and `min(1, 20*mean_wait/max_wait)`. Keeps ordering informative, preserves a "tail matters" signal, but lets near-miss policies (their mean at low rate is often decent) contribute gradient. Expect: many more arms produce monotone improvement instead of returning the reference.

2. **Report per-rate scores and optimize the geometric mean, not a single pooled mean.** The failure is concentrated at 0.13–0.16/s (queue wait 80%, hit rate 0.15). Pooled mean hides that a policy is fine at 0.1 and catastrophic at 0.16. Per-rate scoring forces the search to fix the overload regime. Expect: candidates that help low load but destroy high load get correctly penalized, and TTL-shrinking-under-pressure ideas get selected.

3. **Constrain the search space: freeze `priority` to FCFS-by-arrival (or arrival+small service term), mutate only TTL/pinning.** Diagnostics show every priority mutation caused the collapse; the only known-good region is Continuum's. Restrict best_of_n/evolve/random to the TTL family (the reference's own DOF). Expect: validity rate jumps from ~5% to majority, and the remaining improvements (run_tests pinning) become reachable.

4. **Give the inner LLM the *invalid* feedback and per-rate breakdown, and tell it the priority-is-dangerous prior.** Currently invalid candidates get score 0 and the LLM never sees "you collapsed hit rate at 0.13." Feed the per-rate hit-rate/queue-wait table and a one-line note ("changing priority collapsed hit rate in 100% of attempts; prefer TTL edits"). Expect: far fewer wasted samples on priority rewrites.

5. **Seed the archive with the reference plus small TTL perturbations, and require each evolve child to differ from parent in ≤2 constants.** With a 200-line budget and full rewrites, the LLM rewrites priority every time. Restricting to local edits (the family that works) plus MAP-Elites on (max_ttl, run_tests_ttl) makes 100 iterations actually hill-climb. Expect: evolve beats reference by a few %, not 0.0%.

Root cause summary: the evaluation's hard tail/starvation gate + a prompt that says "change the logic" + a priority function that is secretly load-bearing = a search that only ever rediscovers the reference. Fix the gate and constrain the lever, and the same 100 evals should find the run_tests pinning trade-off the reference already hints at (hit rate 0.77→0.16 under load).