"""Cache/scheduling policy for concurrent coding-agent LLM serving.

Key idea: the dominant cost under load is NOT recomputation (it's tiny, <1%),
it is QUEUE WAIT caused by pinned caches blocking memory. So we pin much more
conservatively than the reference: only short tools whose caches are cheap to
lose get protected, and only for the time we actually expect them to be needed.
Long tools release immediately (cache stays evictable, recompute cost is low).
We also protect on arrival only briefly, and use a service-aware priority that
favours tasks with little attained service / long waits to keep p99 bounded.
"""

# Per-tool pin duration after the tool starts (seconds).
# Short tools: pin just past their typical duration so the returning turn
# finds the cache. Long tools: do not pin (release) -- pinning for tens of
# seconds blocks memory for many other tasks and costs more than the cheap
# recompute of a single long context.
TTL_BY_TOOL = {
    'read_file': 0.30,
    'edit':      0.30,
    'grep':      0.80,
    'bash':      3.00,
    'install':   0.0,    # very long: release
    'run_tests': 0.0,    # very long: release
}
DEFAULT_TTL = 2.0
# Cap so a pin can never block memory for long.
MAX_TTL = 5.0

# On arrival we keep the cache pinned only while it is queued; the engine
# starts a request only if it fits, so a short arrival-pin avoids eviction
# between dequeue decision and start. Use a small fixed ttl.
ARRIVAL_TTL = 2.0

# Priority: smaller runs first. Base on task arrival (FCFS-ish) but let
# tasks that have waited long overtake, and slightly favour tasks with less
# attained service so long tasks (many turns) don't hog the queue.
AGING_START = 15.0
AGING_RATE = 1.0
SERVICE_WEIGHT = 0.02


class Policy:
    def on_turn_complete(self, p, s):
        ttl = TTL_BY_TOOL.get(p.last_tool, DEFAULT_TTL)
        if ttl <= 0.0:
            return ("release", 0.0)
        if ttl > MAX_TTL:
            ttl = MAX_TTL
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        # Keep the cache pinned briefly while the request is queued.
        return "protect"

    def priority(self, p, s):
        base = p.arrival_time
        enq = p.enqueue_time if p.enqueue_time > 0.0 else base
        waited = s.now - enq
        boost = 0.0
        if waited > AGING_START:
            boost = (waited - AGING_START) * AGING_RATE
        # Favour low-service tasks slightly to bound tail latency.
        return base - boost + SERVICE_WEIGHT * p.attained_service