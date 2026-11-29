"""Continuum 风格：按工具预测时长定存活时间，按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
"""

PARAMS = {'default_ttl': 5.0,
 'max_ttl': 60.0,
 'protect_on_arrival': True,
 'pin_cap': 8.0,
 'pressure_bytes': 1200 * 57344,
 'short_ttl': 2.0,
 'ttl_by_tool': {'bash': 7.892,
                 'edit': 0.165,
                 'grep': 0.601,
                 'install': 29.226,
                 'read_file': 0.144,
                 'run_tests': 84.468}}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        # Short tools finish in ~0.1-0.6s; pin them a bit beyond p90 so they
        # survive transient pressure, since they are cheap to keep and frequent.
        if ttl <= 1.0:
            ttl = max(ttl, PARAMS["short_ttl"])
        # Under memory pressure, pinning long tools starves others and the pin
        # often outlives the actual tool anyway; release instead and let LRU keep it.
        pressure = s.gpu_free_bytes < PARAMS["pressure_bytes"]
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        if s.queue_len > 0 and ttl > PARAMS["pin_cap"]:
            # Queue backed up: long tools would pin memory far too long; pin
            # briefly so short waits keep their cache and let LRU hold the rest.
            return ("protect", PARAMS["pin_cap"])
        if pressure and ttl > PARAMS["pin_cap"]:
            # Long tool under pressure: pin only briefly so short waits keep
            # their cache, but memory frees up before the long tail expires.
            return ("protect", PARAMS["pin_cap"])
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        # Already-resident cache first (kv_bytes > 0), then FCFS by arrival.
        cached = 0 if p.kv_bytes > 0 else 1
        return cached * 1e9 + p.arrival_time
