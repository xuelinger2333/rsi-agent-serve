"""Improved scheduling policy.

Key ideas vs the reference:
- Cache protection TTL is tool-predicted, but capped low so long tools
  (run_tests, install) don't pin memory and starve the queue. Instead,
  long-tool caches are "released" (evictable, LRU) so they survive when
  memory is abundant but get evicted first when pressure arrives.
- On arrival, always protect while queued (short window, cheap).
- Priority is a small weighted blend that favors:
    * programs with low attained service (fairness / anti-starvation),
    * programs with small remaining context (fit-in-memory, decode efficiency),
    * programs whose cached KV is currently resident (avoid recompute),
  while keeping arrival order as a tiebreaker.
"""

# Tools whose durations are short: cache will still be warm when the tool
# returns, so a short protect is enough and cheap.
SHORT_TTL = {
    "read_file": 0.20,
    "edit": 0.20,
    "grep": 0.70,
}

# Tools with medium tail: protect a bit but bounded.
MEDIUM_TTL = {
    "bash": 2.0,
}

# Long tools: do NOT pin (would starve queue). Release so cache is evictable
# but still present under low pressure (LRU keeps it around briefly).
LONG_TOOLS = ("run_tests", "install")

DEFAULT_TTL = 1.0
MAX_TTL = 8.0
KV_PER_TOKEN = 57344
KV_BUDGET = 6 * 1024 * 1024 * 1024  # 6 GiB
BUDGET_TOKENS = KV_BUDGET // KV_PER_TOKEN


class Policy:
    def on_turn_complete(self, p, s):
        tool = p.last_tool
        if tool in LONG_TOOLS:
            # Evictable but resident: LRU order preserved by engine.
            return ("release", 0.0)
        if tool in SHORT_TTL:
            ttl = SHORT_TTL[tool]
        elif tool in MEDIUM_TTL:
            ttl = MEDIUM_TTL[tool]
        else:
            ttl = DEFAULT_TTL
        if ttl <= 0 or ttl > MAX_TTL:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        # Protect while queued: brief window, avoids recompute on dispatch.
        return "protect"

    def priority(self, p, s):
        # Lower runs first.
        # 1) Fairness: programs that already consumed lots of GPU time are
        #    deprioritized (attained_service in seconds).
        fairness = p.attained_service * 0.02
        # 2) Fit-in-memory: programs whose context fits comfortably are
        #    preferred; huge contexts are penalized so they don't hog KV.
        fit_penalty = 0.0
        if p.context_tokens > BUDGET_TOKENS * 0.5:
            fit_penalty = 5.0
        elif p.context_tokens > BUDGET_TOKENS * 0.3:
            fit_penalty = 1.0
        # 3) Recompute avoidance: if cache is resident (kv_bytes > 0) and
        #    this is a continuation (turn_index > 0), prefer it slightly.
        resident_bonus = 0.0
        if p.turn_index > 0 and p.kv_bytes > 0:
            resident_bonus = -2.0
        # 4) Arrival order as base (FCFS tiebreaker via enqueue_time too).
        base = p.arrival_time
        return base + fairness + fit_penalty + resident_bonus
