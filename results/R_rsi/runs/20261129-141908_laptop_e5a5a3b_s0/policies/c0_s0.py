"""Continuum 风格：按工具预测时长定存活时间，按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
"""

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
        # Long tools: pin only briefly so big caches don't block memory under load;
        # the cache stays evictable (LRU) for the rest of the tool.
        if ttl > 8.0:
            # Scale the brief pin with predicted tool length, capped at 8s.
            pin = min(8.0, max(2.0, 0.1 * ttl))
            return ("protect", pin)
        if ttl < 0.5:
            ttl = 0.5
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        score = p.arrival_time - 0.5 * p.attained_service
        # Resident cache = cheap turn (no full prefill). Under memory pressure,
        # nudge resident requests ahead so they finish before their cache is lost.
        if p.kv_bytes > 0 and s.gpu_free_bytes < 0.15 * s.gpu_total_bytes:
            score -= 3.0
        return score
