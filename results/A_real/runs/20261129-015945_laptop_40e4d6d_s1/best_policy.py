"""Continuum 风格：按工具预测时长定存活时间，按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
对 run_tests 额外做内存压力自适应：内存紧张时缩短它的 pin，避免长测试占满 KV 拖累全局。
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
        # Memory-pressure adaptation for long-TTL tools: when KV is nearly
        # full, shorten the pin so other requests can make progress. Other
        # tools are short-lived and near-100% hit already, so only scale the
        # long ones (run_tests/install) whose pins dominate under load.
        if p.last_tool in ("run_tests", "install"):
            # Scale by how many of *this request's own* caches would still fit
            # in free memory: a big context is released sooner, a small one
            # keeps its full pin. free/own_kv >= 2 -> scale 1.0.
            own_kv = p.kv_bytes if p.kv_bytes > 0 else p.context_tokens * 57344.0
            free = max(0.0, s.gpu_free_bytes)
            frac = free / own_kv if own_kv > 0 else 0.0
            scale = 0.25 + 0.75 * min(1.0, frac / 2.0)
            ttl = ttl * scale
            if ttl < 8.0:
                ttl = 8.0
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        # FCFS by task arrival, but nudge smaller-context requests ahead so a
        # large prefill does not monopolize the prefill slot and stall decodes.
        prio = p.arrival_time + 0.001 * p.context_tokens
        # Aging: subtract a term that grows with time spent queued, so a
        # request that has waited long eventually overtakes the resident-cache
        # bonus and cannot be starved by it. Capped small so it only matters
        # for genuinely long waits.
        waited = s.now - p.enqueue_time
        if waited > 0:
            prio -= 0.02 * min(waited, 60.0)
        # Under memory pressure, prefer requests whose cache is still resident
        # so they avoid a full recompute. The bonus grows with queue length
        # (more contention -> more value in skipping recompute) but is capped
        # so it only lets a resident request jump a few earlier ones at most.
        if p.kv_bytes > 0 and s.gpu_free_bytes < 0.1 * s.gpu_total_bytes:
            bonus = 0.5 * min(3.0, 1.0 + 0.1 * s.queue_len)
            prio -= bonus
        return prio
