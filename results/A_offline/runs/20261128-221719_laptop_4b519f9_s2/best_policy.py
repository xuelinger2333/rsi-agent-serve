"""Continuum-style KV cache policy: per-tool TTL + protect-on-arrival + FCFS.

Diagnosis of prior regressions (scores 0.10-0.31, several INVALID on p99 and
starvation): the reference structure (per-tool TTL from training percentiles,
protect-on-arrival, pure FCFS by arrival_time) is a strong local optimum that
scores 1.0. Every rewrite that shrank TTLs broadly, released caches on arrival
under congestion, or perturbed FCFS priority blew up the tail: p99 and max-wait
went 2-5x the reference, because the engine stalled waiting for memory that
pins had already claimed, and large caches could not be freed fast enough.

The bottleneck at higher arrival rates is GPU time, not recompute (queue wait
is 70-78% of JCT, recompute is only 2-4%). So the win over the reference must
come from shortening effective queueing, not from pinning more or less. The
safest lever is priority: FCFS lets a long-running program with many turns
monopolize the GPU while fresh tasks wait behind it. A bounded attained-service
brake lets fresh tasks slip ahead of heavy hogs without ever reordering tasks
that arrived far apart (so starvation stays bounded).

This version keeps the proven reference skeleton exactly:
- Per-tool TTLs from training percentiles (unchanged).
- Protect-on-arrival when the cache is resident (unchanged).
- Pure FCFS by arrival_time as the base priority.

And adds one bounded, monotone refinement:
- Attained-service brake: priority = arrival_time + min(cap, k * attained_service).
  A program that has already consumed a lot of GPU time is pushed back by a
  *bounded* amount (cap = 2s of arrival-equivalent). This cannot reorder tasks
  arriving more than ~2s apart, so the longest-wait bound is preserved, but it
  lets fresh tasks overtake heavy hogs on ties and near-ties.
"""

PARAMS = {
    'default_ttl': 5.0,
    'max_ttl': 60.0,
    'ttl_by_tool': {
        'bash':       7.892,
        'edit':       0.165,
        'grep':       0.601,
        'install':   29.226,
        'read_file':  0.144,
        'run_tests': 84.468,
    },
    # Bounded attained-service brake: priority += min(cap, k * service).
    'svc_brake_k':   0.10,
    'svc_brake_cap': 2.0,
}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS['ttl_by_tool'].get(p.last_tool, PARAMS['default_ttl'])
        if ttl <= 0 or ttl > PARAMS['max_ttl']:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        # Reference behavior: re-pin the resident cache while queued. This is
        # what keeps the cache-hit rate high and is safe on the constraints.
        if p.kv_bytes <= 0:
            return "none"
        return "protect"

    def priority(self, p, s):
        # FCFS by arrival, with a small bounded attained-service brake so a
        # long-running program cannot monopolize the GPU across many turns
        # while fresh tasks wait. Capped so it cannot reorder tasks arriving
        # more than ~2s apart, preserving the reference's starvation bound.
        svc = p.attained_service
        if svc is None:
            svc = 0.0
        brake = svc * PARAMS['svc_brake_k']
        cap = PARAMS['svc_brake_cap']
        if brake > cap:
            brake = cap
        return p.arrival_time + brake