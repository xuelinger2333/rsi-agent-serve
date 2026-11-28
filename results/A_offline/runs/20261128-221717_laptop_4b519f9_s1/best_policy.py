"""Continuum-style baseline, extended with a memory-aware arrival pin and a
length-aware priority that stays close to FCFS (so starvation/p99 don't
regress).

Structural changes vs. plain Continuum:
  * on_turn_arrival always protects (matches reference) but with a small
    twist: if the cache is already gone we return "none" (nothing to pin).
  * priority: FCFS by arrival_time dominates. When the queue is long we add
    a bounded short-context preference so the GPU keeps packing work and
    long-context tasks don't monopolize the run slots. FCFS remains the
    primary key; the bonus is small (a few seconds of "arrival time").
  * TTLs are the reference p90 values, unchanged -- shrinking them under
    pressure was the failure mode of earlier attempts (recompute blew up).
"""

PARAMS = {
    "default_ttl": 5.0,
    "max_ttl": 60.0,
    "ttl_by_tool": {
        "bash": 7.892,
        "edit": 0.165,
        "grep": 0.601,
        "install": 29.226,
        "read_file": 0.144,
        "run_tests": 84.468,
    },
    # Priority knobs.
    "queue_long": 10,
    "short_ctx_tokens": 8000,
    "short_ctx_bonus": 3.0,
    "aging": 0.005,
    "aging_cap": 4.0,
}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        # Reference pins on arrival. If the cache is already gone there is
        # nothing to pin, so leave it alone.
        if p.kv_bytes <= 0:
            return "none"
        return "protect"

    def priority(self, p, s):
        # FCFS by task arrival with a tiny, bounded aging kick so heavy
        # tasks don't starve, and a small short-context bonus when the
        # queue is long so run slots keep packing.
        age = p.attained_service * PARAMS["aging"]
        if age > PARAMS["aging_cap"]:
            age = PARAMS["aging_cap"]
        pri = p.arrival_time - age
        if (s.queue_len >= PARAMS["queue_long"]
                and p.context_tokens <= PARAMS["short_ctx_tokens"]):
            pri -= PARAMS["short_ctx_bonus"]
        return pri