## 1. Diagnosis

**a) The tail constraint (p99 ≤ 1.2× ref) is the dominant killer, and it is triggered by the same mechanism every time: priority changes that reshape the queue.** All three shown candidates and ~90% of invalid runs across every arm fail on `tail`, and the failures are catastrophic (p99 2800–3700s vs ref ~910s), not marginal. Reference p99 is already ~900s at 0.1/s — i.e. the reference itself has a long tail dominated by `run_tests`/`install`. Any policy that delays those big jobs (SRPT-on-service, context-size priority, aging) pushes them to the end and inflates p99 by 3–4×. The search is essentially *forbidden from touching the priority function*, which is where the real headroom is, so 90+ candidates get zeroed for a structural change to the one lever that matters.

**b) The reference is already near the floor on the cache side.** Hit rate 0.82–0.96, recompute 0.9–5.3%, forced evictions 0–4. There is almost no cache-side headroom, so TTL tweaks (what `continuum_tuned` and `random_search` mostly do) can't help — hence best valid improvement of only 1.4% and 0% valid for random search.

**c) `s.stats` being empty is stated, yet every candidate's priority is evaluated fresh per scheduling pass with no memory — the LLM keeps trying to build fairness/aging schemes that require queue-state memory and thereby creates starvation (every candidate shown has either tail or starvation failures, often both).** Aging terms with unchecked slopes (0.5/s, 2.0/s) directly cause the starvation failures (36 of them in best_of_n).

**d) Search never gets gradient.** 92–98% of candidates are invalid → score 0 → no ranking signal. `best_of_n` and `evolve` are effectively random walk; evolve converges back to reference because that's the only thing that reliably passes validity.

**e) Some invalid runs are trivial format errors (banned_name, syntax_error, missing_class, policy_error) — 8 candidates wasted on non-policy issues.**

## 2. Proposed changes (ranked)

1. **Relax the tail rule to a per-rate, per-seed *relative-to-reference-on-same-seed* guard with a wider band, e.g. p99 ≤ 2.0× ref and mean-JCT ≤ 3× ref, and report tail violations as a soft penalty rather than score-0.** Expect: valid rate jumps from ~5% to ~40–60%, and the priority-function search actually gets signal. If priority changes really can't beat reference without blowing p99, this will show up as *valid but worse* rather than *invalid*.

2. **Add a "priority-structure" arm: a parametric family where the priority formula is a small DSL (weights on arrival_time, attained_service, context_tokens, kv_resident, queue_wait, with bounded aging), searched by TPE — not free-form LLM rewrites.** Expect: explores the priority lever safely, keeps p99 bounded by construction, and beats reference >5%.

3. **Constrain the LLM prompt: forbid aging/fairness terms unless bounded (e.g. `min(wait, W)` with W ≤ 2s) and require the candidate to pass a validity dry-run before being scored.** Expect: starvation failures drop from 36 to near 0; wasted candidates drop.

4. **Pre-screen candidates with a syntax/import/class check + one cheap simulation run before the full 6-run scoring.** Expect: recovers the ~8 format-error candidates and lets 100 evals cover 100 real policies.

5. **Feed per-tool cache-hit-rate diagnostics (already produced) back into the *prompt* as the primary signal, not just JCT, and explicitly tell the LLM that cache headroom is ~exhausted so only priority/queueing changes can help.** Expect: fewer TTL-only rewrites (which are all invalid or ~1% better), more priority experiments — combined with change 1, this is where the >5% wins will come from.