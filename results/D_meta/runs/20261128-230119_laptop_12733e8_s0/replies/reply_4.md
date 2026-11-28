## 1. Diagnosis

**A. The evaluation is dominated by a hard tail constraint that punishes any non-FCFS priority.** All three arms fail overwhelmingly on `tail` (89–97 of 100) and `starvation`. The reference has p99 ≈ 900–950s at every load; the candidates get p99 1500–3700s. Look at what the invalid candidates have in common: they all changed `priority()`. Every one that does so collapses at 0.13–0.16/s (JCT 1000–1750 vs ref 156–208) because SRPT/aging/context-first reordering destroys the FCFS-compatible cache-hit pattern: hit rate falls from 0.82–0.91 to 0.12–0.30, queue wait goes to 80% of JCT. The search can never *see* this — invalid = score 0, no gradient. So the search is exploring the one dimension (priority) that the rules make fatal, and getting zero signal on the dimension (TTL) that actually matters.

**B. Score is 0/1 with no partial credit, so TPE/evolve/random get no gradient.** continuum_tuned found 8 valid candidates, best −1.4%; evolve best −0.4%, returned to reference. Median raw JCT is 4.6–6.3× — the population is almost entirely catastrophic, so ranking is by luck, not by quality. 92/100 candidates "ran" but 89 invalid.

**C. The feedback the LLM gets is aggregate-only and identical to the reference's**, so it never learns *which* change caused the tail blowup. The candidates' own diagnostics (hit-rate collapse at 0.13/s) never reach the next prompt.

**D. Structural mismatch: reference is FCFS by task; every LLM instinct (SRPT, aging, cache-bonus) breaks the invariant that keeps hit rate high.** The prompt even invites "change decision logic, not constants," pushing away from the one safe axis.

## 2. Proposed changes (ranked)

1. **Make priority a fixed, non-negotiable FCFS** (or expose it as a read-only reference function) and search only over `on_turn_complete` TTLs / `on_turn_arrival`. Expect valid rate to jump from ~2–8% to >50%, and best JCT to improve materially — the TTL axis under higher load (run_tests hit 0.16 vs 0.77 at 0.16/s) is where real headroom is.
2. **Replace 0/1 validity with a continuous penalty**: score = ref_JCT/cand_JCT × min(1, ref_p99/cand_p99) × min(1, 20·mean_wait/max_wait). Gives TPE/evolve a gradient through the tail wall. Expect evolve to stop collapsing to reference.
3. **Feed per-candidate diagnostics back into the prompt** (hit-rate by tool, queue-wait fraction, which run invalidated and why). Currently candidates can't see that their priority change caused hit-rate collapse.
4. **Per-run scoring, not aggregate**: report min over runs, and require validity on the *reference seed set* only — currently 3 rates × 2 seeds with 1.2× p99 is a razor-thin target the reference barely passes itself (0.96 hit rate at 0.1/s already).
5. **Warm-start / constrain the family**: seed random_search and evolve with the reference policy plus a single TTL parameter perturbed, and forbid edits to `priority`. Expect the "returned to reference" attractor to become the *floor* rather than the ceiling.