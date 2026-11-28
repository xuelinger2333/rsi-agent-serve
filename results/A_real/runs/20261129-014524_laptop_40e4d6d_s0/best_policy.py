"""Continuum 风格：按工具预测时长定存活时间，按任务先来后到服务。"""

PARAMS = {'default_ttl': 5.0,
 'max_ttl': 60.0,
 'protect_on_arrival': True,
 'ttl_by_tool': {'bash': 7.892,
                 'edit': 0.165,
                 'grep': 0.601,
                 'install': 29.226,
                 'read_file': 0.144,
                 'run_tests': 84.468}}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        # Only yield long tool caches when memory is truly scarce.
        if ttl > 8.0 and s.gpu_total_bytes > 0:
            head = s.gpu_free_bytes / s.gpu_total_bytes
            if head < 0.10 and s.queue_len > 8:
                ttl = min(ttl, 20.0)
            # As the queue grows, long-tool pins are the biggest memory
            # blockers; shrink them progressively so waiting requests can
            # start, without touching the short-tool ttls.
            if s.queue_len > 4:
                shrink = 1.0 + 0.15 * (s.queue_len - 4)
                ttl = min(ttl, ttl / shrink)
                ttl = max(ttl, 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        # FCFS by task arrival, but give an in-flight task (already finished
        # turns) a bounded effective-arrival boost so a long multi-turn task
        # is not repeatedly bumped behind freshly-arrived short tasks. The
        # boost is capped so a task can never jump ahead of one that arrived
        # more than BOOST seconds earlier (no starvation).
        BOOST = 12.0
        base = p.arrival_time - BOOST if p.turn_index > 0 else p.arrival_time
        # Under memory pressure, prefer requests we can start right away
        # (cache still resident) over ones that would need a costly recompute.
        if p.kv_bytes <= 0 and s.gpu_total_bytes > 0:
            head = s.gpu_free_bytes / s.gpu_total_bytes
            if head < 0.10 and s.queue_len > 8:
                base += 2.0
        return base
