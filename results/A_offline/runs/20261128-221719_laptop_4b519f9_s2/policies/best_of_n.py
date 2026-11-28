"""Adaptive KV-cache retention policy.

Key ideas:
- Very short tools (read_file, edit, grep) finish almost instantly; the cache
  is worth keeping but pinning it long wastes memory.  Use a small ttl that
  matches the tool's p90/p99 so the cache survives the tool with high
  probability but is released quickly if memory is needed.
- Long tools (run_tests, install) hold memory for a long time.  Pinning them
  blocks everyone else, so instead release them (evictable, LRU) and let the
  engine decide; recompute cost is paid only if memory is actually tight.
- bash is bimodal: usually short, occasionally long.  Pin for the short
  regime only (a few seconds); if it runs long, the pin expires naturally.
- On arrival, protect briefly so a queued request's cache is not evicted
  while it waits for a slot.
- Priority: earliest arrival (FCFS) but with a mild aging boost for programs
  that have already used little service and have been waiting, to avoid
  starvation; plus short-context preference to start cheap requests first
  when a slot frees up.
"""

PARAMS = {
    # ttl for tools we pin (short-lived tools: finish fast, release soon)
    "ttl_by_tool": {
        "bash": 3.0,
        "edit": 0.5,
        "grep": 1.5,
        "read_file": 0.5,
        "install": 0.0,     # do not pin; release (evictable)
        "run_tests": 0.0,   # do not pin; release (evictable)
    },
    "default_ttl": 2.0,
    "arrival_protect_ttl": 5.0,
    "max_ttl": 30.0,
}

# Tools for which we deliberately do NOT pin (release instead).
RELEASE_TOOLS = frozenset(("install", "run_tests"))


class Policy:
    def on_turn_complete(self, p, s):
        tool = p.last_tool
        if tool in RELEASE_TOOLS:
            # Long tool: keep cache but evictable, so others can use memory.
            return ("release", 0.0)
        ttl = PARAMS["ttl_by_tool"].get(tool, PARAMS["default_ttl"])
        if ttl <= 0:
            return ("release", 0.0)
        if ttl > PARAMS["max_ttl"]:
            ttl = PARAMS["max_ttl"]
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        # If memory is very tight and this program has a big cache, don't
        # pin it (it would block others); otherwise protect briefly so the
        # cache survives while queued.
        kv = p.kv_bytes
        total = s.gpu_total_bytes or 1
        if kv > 0.35 * total and s.queue_len > 1:
            return "release"
        return "protect"

    def priority(self, p, s):
        # Base: FCFS by task arrival time.
        base = p.arrival_time

        # Aging: programs that have waited a long time in the queue get a
        # boost so they cannot starve under heavier load.
        now = s.now
        wait = now - p.enqueue_time if p.enqueue_time is not None else 0.0
        if wait > 0:
            # Subtract up to a few seconds worth of priority per ~10s wait.
            base -= min(wait * 0.5, 60.0)

        # Mild preference for programs with small context: they start
        # quickly and free the slot, improving throughput when memory is
        # tight (they are more likely to fit).
        # Scale: context_tokens up to ~112k; give at most ~10s advantage.
        base += (p.context_tokens / 112347.0) * 10.0

        return base
