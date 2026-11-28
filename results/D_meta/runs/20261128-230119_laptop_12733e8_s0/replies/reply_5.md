## 1. Diagnosis (ranked)

1. **The tail constraint is a cliff that kills nearly every structurally-different candidate.** 89–97 of ~100 candidates per arm are invalidated by `p99 > 1.2×ref` — and p99 is dominated by a *few* long `run_tests` tasks (p90=84s, p99=241s). Any policy that changes priority order (SRPT, aging) delays the long tasks and blows the p99 ceiling even when *mean* JCT is better. So the search is punished for exactly the structural change it was told to make. Valid-but-worse is rare; the best valid result is −1.4%/−0.4%, and evolve converges back to the reference — the signal is a needle in a haystack of invalid-0s.

2. **Score 0 for invalid candidates destroys all gradient.** 8/100, 0/100, 2/92, 2/98 valid. TPE and evolution only see "0" for 90%+ of the space, so they cannot learn *how close* an invalid candidate was. The one candidate with better mean JCT at low load (154.0 vs 147.3) still got 0.

3. **Starvation and tail failures are correlated with load**, so 2 seeds × 3 rates is too noisy: candidates fail on *one* (rate,seed) cell and score 0. The listed candidates all fail specifically at 0.13/0.16 — the saturated regime — where any priority change causes head-of-line blocking. The search never gets credit for the 0.1 regime where it's competitive.

4. **`best_of_n`/`evolve` prompt pushes "change the decision logic" but gives no feedback on *why* invalids failed beyond the raw tail number**, and the reference feedback itself shows the real bottleneck (run_tests hit rate 0.77→0.16 under load, queue wait 17% of JCT) yet the LLM is told to rewrite wholesale rather than make one targeted change and keep the rest.

## 2. Proposed changes (ranked)

1. **Replace hard 0 with graded penalty.** Score invalid candidates as `ref_time/cand_time × 0.2` (or `1/(1+excess_p99_ratio)`) instead of 0. Expect: TPE/evolve stop collapsing to the reference; valid-rate rises and the mean-JCT signal survives.

2. **Relax/redefine the tail rule.** Use `p99 ≤ 1.2×ref` *only* on the mean over runs, or raise to 1.5×, or measure p95 instead of p99 (p99 is single-task noise given 240 tasks and 241s tool outliers). Expect: the ~90% tail-invalid rate drops sharply; real improvements become scoreable.

3. **Add per-rate scores and optimize the mean with per-cell reporting**, not a single worst-cell veto. Expect: candidates good at low load but bad at saturation are visible, and the search can be guided toward the saturated regime explicitly.

4. **Make feedback actionable per failure:** report *which* (rate,seed), *which* metric, and the delta, plus "the reference's weakness is run_tests hit-rate under load; change ONE thing." Expect: fewer wholesale rewrites like the SRPT/aging candidates that tank hit-rate to 0.1.

5. **Seed the search with the reference plus small perturbations (TTL constants only) as a baseline population**, and require evolve parents to be *valid* candidates. Expect: evolution climbs from a valid starting point instead of wandering in invalid space and returning the reference.