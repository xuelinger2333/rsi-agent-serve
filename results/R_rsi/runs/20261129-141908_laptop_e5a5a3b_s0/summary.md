# R 搜索方法自我改进 — 20261129-141908_laptop_e5a5a3b_s0

标定 `cs528_3090_qwen25_7b`；到达率 [0.07, 0.08, 0.09]；每次搜索最多 40 次大模型调用；种子 [0, 1, 2]；大模型 deepseek-flash（改策略和改搜索方法是同一个模型）。

**结论：保留到 g1；g0 -3.3%；g1 -13.3%；g2 -13.1%；对照（第 0 代重跑）-1.8%**

数值是策略的平均完成时间相对默认 Continuum 的变化（%），负数更快；每格几个数按种子顺序排列。

| 代 | 起点 | evolve 集（搜索时看到） | 平均 | select 集（没见过） | 平均 | 调用次数 | 估算花费(元) | 保留 |
|---|---|---|---|---|---|---|---|---|
| g0 | fitted | -10.5 / -7.8 / -7.3 | -8.6 | -10.1 / -8.7 / +9.0 | -3.3 | 120 | 0.22 | 是 |
| g1 | tuned | -12.5 / -12.8 / -20.8 | -15.3 | -3.6 / -14.0 / -22.4 | -13.3 | 112 | 0.20 | 是 |
| g2 | tuned | -12.0 / -9.6 / -17.5 | -13.1 | -10.8 / -6.0 / -22.4 | -13.1 | 73 | 0.14 | 否 |
| c0（对照） | fitted | -5.7 / -0.1 / -1.0 | -2.2 | -5.5 / +0.2 / -0.0 | -1.8 | 92 | 0.14 | - |

参照：只做数值调参、不用大模型，select 集上是 -10.8 / -14.1 / -16.7，平均 -13.9。

## g1 的方法（由大模型根据 g0 的记录提出）

- 诊断：All three seeds hit the 40-call cap with gains still arriving late (last gain at calls 33-39), and the best-found (-8.6%) often trails numeric tuning alone (-12.0%, -14.3% on seeds 0/2). The searches are wasting calls on two failure modes: (1) priority() returning tuples, which is invalid and burned ~4 calls per seed; (2) on_turn_arrival/on_turn_complete memory-pressure edits that reliably blow the p99/starvation rules (many +90% to +280% INVALID). Meanwhile the productive vein is priority() tie-breaks and per-program history TTL caps, which gave the accepted gains. Guidance should forbid tuple returns, forbid releasing queued pins, and push toward priority() and history-based TTL edits.
- 预期：Fewer invalid candidates (no tuple-priority or queued-release failures), more accepted priority()/history-TTL edits, and a best-found at or below the tuned start (-12% to -14%) rather than trailing it.
- 方法：`{"start": "tuned", "temperature": 0.6, "parallel": 4, "history_len": 12, "max_change_lines": 8, "patience": 20}`
- 给内层模型追加的指导：Start from the tuned policy (it already beats most found policies). Focus edits on priority() and on per-program tool_history-based TTL caps in on_turn_complete; these gave the accepted gains. HARD RULES: priority() must return a single float (never a tuple, never a list) — tuple returns are invalid and waste calls. Do NOT change on_turn_arrival to 'release' or make queued pins conditional on memory/queue length; every such edit caused p99/starvation INVALID. Do NOT shorten run_tests/install TTLs globally or release long-tool caches under pressure; those also caused INVALID. Prefer small, additive, bounded changes (a bias term, a cap multiplier, a tie-break offset) over restructuring. One change per patch.

## g2 的方法（由大模型根据 g1 的记录提出）

- 诊断：The tuned start is strong (-8 to -14%), and searches mostly found gains via tool_history-based TTL caps and priority() biases, but many calls were wasted on near-duplicate priority() tweaks that returned ~0% (seeds 0 and 2 show long flat stretches, e.g. calls 20-32 and 24-32). Seed 1 kept improving until call 33, showing the search space isn't exhausted. The guidance over-restricts (bans on on_turn_arrival, bash TTL) and doesn't push toward the productive direction: per-program history caps on long-tail tools plus evicted-cache priority biases. Parallel=4 with history_len=12 causes the LLM to repeat rejected ideas. Raise temperature slightly, tighten guidance toward the two proven structural levers, and reduce wasted calls.
- 预期：Fewer wasted near-duplicate priority() calls and more accepted history-cap / evicted-cache-bias edits, pushing mean best-found below -16% across seeds.
- 方法：`{"start": "tuned", "temperature": 0.75, "parallel": 3, "history_len": 16, "max_change_lines": 10, "patience": 14}`
- 给内层模型追加的指导：Start from the tuned policy. Two structural levers have produced nearly all accepted gains: (1) per-program tool_history-based TTL caps in on_turn_complete for long-tail tools (run_tests, install, bash) using min/mean/max of observed durations with a modest multiplier and floor; (2) priority() biases that favor queued requests whose last tool was long-tail AND whose cache was evicted (kv_bytes==0), so they re-prefill sooner. Focus edits there. HARD RULES: priority() must return a single float, never a tuple/list. Do NOT change on_turn_arrival to 'release' or make queued pins conditional on memory/queue length (caused INVALID). Do NOT globally shorten run_tests/install TTLs or release long-tool caches under pressure (caused INVALID). Avoid near-duplicate priority() bias tweaks that only shift a constant by ±0.1 — they almost always return ~0%. Prefer one substantive change per patch: a new history statistic (min/median/max), a new tool class in the cap, or a new evicted-cache bias term.

大模型调用 399 次，输入 1093648 token（命中缓存 691840），输出 77187 token，按 .env 单价估算约 0.72 元。

- 每次搜索的逐次尝试在 `searches/`，外层看到的材料和原始回复在 `methods/`，各搜索的最终策略在 `policies/`。

