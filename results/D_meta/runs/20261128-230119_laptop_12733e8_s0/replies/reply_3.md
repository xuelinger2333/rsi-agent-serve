## 1. Diagnosis (ranked)

**a) The tail constraint is doing all the work, and it is noise-dominated.** 89/92 best_of_n, 94/98 evolve, 97/100 random candidates died on "tail" (p99 > 1.2× ref). At rate 0.16 the ref p99 is already 948s on a 240-task run — a handful of jobs. Any priority change that reorders even slightly reshuffles which 2–3 jobs land in the tail, so p99 is essentially a coin flip. The search is rejecting ~95% of candidates for a reason that carries almost no signal about mean JCT, which is the actual score. Every arm's *raw* median JCT is 4.6–6.3× reference: the survivors are the ones that happened to preserve FCFS order.

**b) The signal is invisible to the optimizer.** Every LLM candidate that changed priority (SRPT, aging, cache-bonus) collapsed to 5× reference because at 0.13–0.16/s *any* non-FCFS ordering blows up the queue (hit rate 0.9→0.2, queue wait 1%→80%). The feedback text never says "priority changes are catastrophic at 0.16/s"; it just says "invalid: tail." So the LLM keeps proposing structural priority rewrites and keeps getting 0. The only 2 valid best_of_n candidates were the ones that reverted to FCFS — hence "evolve returned the reference to within 1%."

**c) TTL changes are also invisible because they're swamped by priority.** The interesting lever (run_tests hit rate 0.77→0.16, recompute 0.9%→5.3%) is real but small relative to the priority blowups. No candidate cleanly isolated it.

**d) Invalid-reason labels are too coarse.** "tail" conflates "slightly worse p99" with "10× worse"; the LLM can't tell a 1.25× miss from a 3.7× miss, so it can't learn the boundary.

## 2. Proposed changes (ranked)

1. **Drop or loosen the per-run p99 gate to the *mean over runs* (e.g. mean p99 ≤ 1.2× ref mean p99), and report p99 ratio per run in feedback.** Expect: valid rate jumps from ~2–8% to 30–60%, giving the optimizer actual gradient on mean JCT. If wrong, means are also noise-dominated.

2. **Report a "priority-sensitivity" warning in feedback when queue-wait% exceeds ~5%**, explicitly: "your priority reordering caused 80% queue wait; revert priority toward FCFS." Expect: LLM stops proposing SRPT/aging; candidates cluster near reference and TTL tweaks start mattering.

3. **Freeze priority for a dedicated arm (or seed the family with `priority = arrival_time`).** Run `evolve`/`best_of_n` with priority fixed to FCFS so all mutation budget goes to TTL/pressure logic, the only lever that showed headroom (run_tests hit rate). Expect: first real beats-reference candidates.

4. **Make the invalid reason quantitative**: instead of `tail=94`, emit `tail: p99 2.8× (worst run rate=0.13 seed=1000)`. Expect: LLM can target the specific rate/seed regime.

5. **Add a cheap surrogate screen before full eval**: score candidates on 1 seed × 3 rates and only run the full 6-run eval if within 1.5× on the cheap screen. Expect: 100 evals buy ~3× more effective exploration; continuum_tuned already shows the landscape is flat (0.97–1.10), so budget is being wasted on near-duplicates.