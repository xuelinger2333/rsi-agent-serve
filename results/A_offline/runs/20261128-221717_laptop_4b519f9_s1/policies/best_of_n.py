"""Adaptive cache retention + fair-share priority.

Structural changes vs Continuum:
- Long tools (run_tests, install, bash outliers) are NOT protected for their p99.
  Pinning an 84s cache blocks the whole GPU; recompute is cheaper than blocking.
  We cap protection at p75 and only if the program's cache is small enough that
  the pin won't starve the budget.
- Fair-share priority (arrival_time + attained_service/alpha) prevents starvation
  and favors short tasks (SRPT-like) which cuts mean JCT.
- On arrival we only protect if the cache is small (won't block others); large
  contexts are released so they're evictable while queued.
"""

KV_BYTES_PER_TOKEN = 57344
KV_BUDGET_BYTES = 6 * 1024 * 1024 * 1024

# TTL by tool: p75-ish, not p99, so we don't over-pin long tools.
# Short tools: pin near p90 (cheap, high hit). Long tools: pin near p75.
TTL_BY_TOOL = {
    "read_file": 0.14,
    "edit": 0.17,
    "grep": 0.60,
    "bash": 8.0,        # p90 ~ 7.9, p75 ~1.0; p75 too short, p90 ok
    "run_tests": 40.0,  # p75 ~40; p90 84 is too long to pin
    "install": 30.0,
}
DEFAULT_TTL = 5.0

# Fair-share priority weight: priority = arrival + attained_service / ALPHA.
# Large ALPHA -> closer to FCFS; small ALPHA -> aggressive SRPT fairness.
ALPHA = 4.0

# If a program holds more than this fraction of KV budget, don't pin it
# (pin would starve everyone else).
PIN_BUDGET_FRACTION = 0.25


class Policy:
    def on_turn_complete(self, p, s):
        ttl = TTL_BY_TOOL.get(p.last_tool, DEFAULT_TTL)
        # If the cache is large relative to budget, don't pin — release so
        # others can proceed; recompute cost is bounded.
        if p.kv_bytes > PIN_BUDGET_FRACTION * KV_BUDGET_BYTES:
            return ("release", 0.0)
        # If GPU is already very full, prefer release for medium tools so we
        # don't create a pin pile-up.
        if ttl > 10.0 and s.gpu_free_bytes < 0.15 * KV_BUDGET_BYTES:
            return ("release", 0.0)
        if ttl <= 0.0:
            return ("evict", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        # Protect on arrival only if the cache is small enough that holding it
        # while queued won't block others. Large contexts -> release.
        if p.kv_bytes > PIN_BUDGET_FRACTION * KV_BUDGET_BYTES:
            return "release"
        # If the queue is deep and memory tight, let large caches be evictable.
        if s.queue_len > 8 and s.gpu_free_bytes < 0.10 * KV_BUDGET_BYTES:
            if p.kv_bytes > 0.10 * KV_BUDGET_BYTES:
                return "release"
        return "protect"

    def priority(self, p, s):
        # Fair-share: earliest virtual finish time. Prevents starvation and
        # favors short remaining work (approximated by low attained_service).
        return p.arrival_time + p.attained_service / ALPHA
