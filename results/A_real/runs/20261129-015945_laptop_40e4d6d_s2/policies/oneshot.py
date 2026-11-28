"""Balanced policy: fair-share priority + moderate per-tool TTL protection.

Key ideas:
- Protection TTLs are set near the median (not p90) so memory is not pinned
  by long-tail tool runs; a short extra window covers the common case cheaply.
- run_tests gets a long-ish TTL because recompute is very expensive, but we
  avoid pinning for the 84s p90 (too much memory pressure); instead we pin
  moderately and let the LRU handle the tail.
- Priority mixes arrival_time with attained_service (shortest-attained-first
  weighted) so short tasks are not blocked behind long ones (avoids
  starvation and reduces mean JCT).
"""

# Per-tool protection TTL (seconds). Chosen near median so we don't over-pin;
# long tools still get a decent window because recompute is costly.
TTL_BY_TOOL = {
    'bash':      1.5,    # p50 0.57, p75 1.02 -> cover most quick bashes
    'edit':      0.30,   # p90 0.17, p99 0.25 -> tiny
    'grep':      0.80,   # p90 0.60, p99 1.34
    'install':   30.0,   # rare, long
    'read_file': 0.30,   # p90 0.14, p99 0.23
    'run_tests': 20.0,   # covers most run_tests without pinning p90 tail
}
DEFAULT_TTL = 1.0
MAX_TTL = 60.0

# Priority weights: smaller runs first, but age by arrival_time + attained_service
# to guarantee fairness. Weight on attained_service approximates shortest-
# remaining-processing-time fairness and prevents starvation.
W_ARRIVAL = 1.0
W_SERVICE = 1.0

# Threshold: contexts above this fraction of budget are not worth protecting on
# arrival (they'd pin too much memory while queued).
PROTECT_ARRIVAL_TOKEN_FRAC = 0.5
KV_BYTES_PER_TOKEN = 57344
KV_BUDGET_BYTES = 6 * (1024 ** 3)


class Policy:
    def on_turn_complete(self, p, s):
        ttl = TTL_BY_TOOL.get(p.last_tool, DEFAULT_TTL)
        if ttl <= 0.0 or ttl > MAX_TTL:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        # Only pin while queued if the context is small enough that pinning
        # it does not block other work. Large contexts stay evictable.
        if p.kv_bytes <= 0:
            return "none"
        budget_frac = p.kv_bytes / KV_BUDGET_BYTES
        if budget_frac <= PROTECT_ARRIVAL_TOKEN_FRAC:
            return "protect"
        return "release"

    def priority(self, p, s):
        # Fair-share ordering: age by arrival and by attained service so
        # long-running tasks do not starve short ones and vice versa.
        return W_ARRIVAL * p.arrival_time + W_SERVICE * p.attained_service
