"""Continuum 风格：按工具预测时长定存活时间，优先服务缓存仍热的请求。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
"""

PARAMS = {'default_ttl': 5.0,
 'max_ttl': 60.0,
 'protect_on_arrival': True,
 'warm_boost': 1.5,
 'long_tools': ('run_tests', 'install'),
 'long_cap_lo': 20.0,
 'long_cap_hi': 84.468,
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
        if p.last_tool in PARAMS["long_tools"]:
            # Under memory pressure, cap the huge pin so it cannot block others.
            frac = 0.0
            if s.gpu_total_bytes > 0:
                frac = s.gpu_free_bytes / s.gpu_total_bytes
            # Shrink the cap further as the queue grows: a long pin is only
            # worth holding when few other requests are contending.
            qpen = 1.0 / (1.0 + 0.15 * s.queue_len)
            frac = max(0.0, min(1.0, frac)) * qpen
            lo, hi = PARAMS["long_cap_lo"], PARAMS["long_cap_hi"]
            cap = lo + (hi - lo) * frac
            if ttl > cap:
                ttl = cap
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        # Warm-cache requests first (reuse KV, avoid recompute); cold requests
        # after. Among warm requests, serve the cache that has waited longest
        # (earliest enqueue) so it is not evicted before it can run.
        if p.kv_bytes > 0:
            return p.enqueue_time - PARAMS["warm_boost"]
        return p.arrival_time + 1.0e6
