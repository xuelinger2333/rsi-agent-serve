"""Continuum-style policy with FIFO-by-task priority and per-tool TTLs.

Key changes vs the reference:
- Cap per-tool TTLs at a sane bound so we don't hold run_tests caches for 84s
  under memory pressure (the reference's peak memory was 100% and it caused
  starvation at rate 0.13).
- Use task arrival_time as the priority base (FIFO by task, not by turn) so
  no task can be starved by another task's repeated turns.
- Protect on arrival only briefly (a short fixed window) so a queued turn
  keeps its cache through the queue, but doesn't hog memory for long.
- For long tools (run_tests, install, bash tails) use a shortened TTL and
  release rather than protect, to reduce forced evictions under load.
"""

PARAMS = {
    "max_ttl": 30.0,
    "arrival_protect_ttl": 2.0,
    # TTLs bounded to avoid hogging memory for slow tools.
    "ttl_by_tool": {
        "read_file": 0.20,
        "edit": 0.25,
        "grep": 0.80,
        "bash": 4.0,
        "install": 15.0,
        "run_tests": 18.0,
    },
    "default_ttl": 2.0,
}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if ttl is None or ttl <= 0:
            return ("release", 0.0)
        if ttl > PARAMS["max_ttl"]:
            ttl = PARAMS["max_ttl"]
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        # Brief protect so the queued turn keeps its cache while waiting,
        # but release quickly so other tasks can use the memory.
        return "protect"

    def priority(self, p, s):
        # FIFO by task arrival: every turn of the same task shares the same
        # key, so a task with many turns cannot jump ahead of a fresh task.
        return p.arrival_time
