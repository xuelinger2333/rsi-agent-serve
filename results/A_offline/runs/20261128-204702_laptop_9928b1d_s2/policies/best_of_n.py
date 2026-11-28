"""Tool-aware TTL policy with starvation-safe priority and memory-aware protection.

Key ideas:
- Predict tool duration per tool; protect cache for a TTL roughly matching the
  p75/p90 of that tool's duration (protect only while it probably pays off).
- For long tools (run_tests, install) protecting the whole duration wastes GPU
  memory that other requests could use.  Instead, protect only a short while
  and let LRU take over — but make sure the request is likely to be re-run soon.
  We protect long tools for a bounded window; the cache stays evictable after.
- Priority blends task arrival with per-program attained_service (shortest
  attained service first among similar arrivals) to avoid starvation and to
  reduce mean completion time.  Strict FCFS by arrival_time starves late
  arrivals behind a long run_tests task; we bias toward programs that have
  received little service so far, but still respect arrival order.
- on_turn_arrival: protect briefly so the queued request's cache survives
  while it waits in queue (queued requests are cheap to protect because they
  will start soon).
"""

# p50/p75/p90 tool durations from the workload stats.
# ttl here is how long we pin the cache after the turn completes.
TTL_BY_TOOL = {
    "read_file": 0.20,    # p90 ~0.14, small buffer
    "edit":      0.25,
    "grep":      0.70,
    "bash":      2.00,    # p50 0.57, p75 1.02, p90 7.89; short protect
    "install":   30.0,    # rare, long — protect fully (only 2 samples)
    "run_tests": 20.0,    # p50 16.8, p75 40; protect p50-ish, let LRU after
}

DEFAULT_TTL = 1.0
MAX_TTL = 60.0

# Constants for priority function.
# Priority is a small number = runs first.
# We use: arrival_time + alpha * attained_service - beta * queue_age_bonus.
# Simpler and robust: attained_service biased FCFS.
SERVICE_WEIGHT = 0.5
AGE_WEIGHT = 0.02
MAX_WAIT_BONUS = 30.0  # cap so starvation is bounded


class Policy:
    def on_turn_complete(self, p, s):
        ttl = TTL_BY_TOOL.get(p.last_tool, DEFAULT_TTL)
        if ttl <= 0.0:
            return ("release", 0.0)
        if ttl > MAX_TTL:
            ttl = MAX_TTL
        # If GPU is very full, shorten protection to avoid blocking others.
        # gpu_free_bytes is post-turn-completion, cache still resident.
        total = s.gpu_total_bytes or 1
        free_frac = s.gpu_free_bytes / total
        if free_frac < 0.02:
            # Tight memory: only protect very short tools, otherwise release.
            if ttl > 2.0:
                return ("release", 0.0)
            ttl = min(ttl, 0.5)
        elif free_frac < 0.10:
            if ttl > 8.0:
                ttl = 8.0
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        # Queued request: protect briefly while it waits so its cache survives
        # until it starts.  Queue wait is usually short; a modest pin works.
        # But if the cache was already evicted (kv_bytes == 0), nothing to do.
        if p.kv_bytes <= 0:
            return "none"
        return "protect"

    def priority(self, p, s):
        # Blend arrival order with attained service to reduce mean JCT and
        # prevent starvation.  Programs with little service go earlier.
        # queue_age_bonus: waiting longer pulls priority down (runs sooner).
        now = s.now
        age = now - (p.enqueue_time or now)
        if age < 0:
            age = 0.0
        bonus = AGE_WEIGHT * age
        if bonus > MAX_WAIT_BONUS:
            bonus = MAX_WAIT_BONUS
        return p.arrival_time + SERVICE_WEIGHT * p.attained_service - bonus
