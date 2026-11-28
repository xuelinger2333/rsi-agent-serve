"""Continuum 风格：按工具预测时长定存活时间，按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
"""

PARAMS = {'default_ttl': 14.087543144201367,
 'max_ttl': 113.54582763182536,
 'protect_on_arrival': True,
 'ttl_by_tool': {'bash': 20.311,
                 'edit': 0.435,
                 'grep': 1.565,
                 'install': 77.504,
                 'read_file': 0.379,
                 'run_tests': 217.751},
 # Cached-program boost: subtracted from arrival_time (seconds). Small so that
 # tasks arriving more than ~this many seconds apart keep strict FCFS order,
 # which bounds any reordering delay and prevents starvation.
 'cache_boost': 8.0,
 # Extra boost for requests whose preceding tool was long (cache at high risk
 # of being evicted during a long tool wait). Scaled by tool length.
 'long_tool_boost': 6.0,
 # Extra boost applied only when GPU free memory is critically low and this
 # request's cache is still resident: under pressure, start cached requests
 # sooner before their caches are evicted.
 'pressure_boost': 4.0,
 # Free-memory fraction (of total) below which the pressure boost kicks in.
 'pressure_frac': 0.10,
 # Reference KV footprint (bytes) at which the cache boost reaches full
 # strength; larger contexts scale up to 2x, smaller contexts scale down.
 'kv_ref_bytes': 8000 * 57344}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if p.last_tool == "run_tests":
            # If prior run_tests for this program were fast, its next test will
            # likely also return quickly: no need to pin memory for so long.
            prior = [d for (name, d) in p.tool_history if name == "run_tests"]
            if prior:
                mean_prior = sum(prior) / len(prior)
                if mean_prior < 16.82:          # below the run_tests p50
                    ttl = min(ttl, 40.0)
                elif mean_prior < 40.05:        # below the run_tests p75
                    ttl = min(ttl, 90.0)
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        # FCFS by arrival, with a small boost for requests whose KV cache is
        # still resident so we start them before their cache gets evicted.
        # The boost is much smaller than typical inter-arrival gaps, so it
        # only breaks near-ties and cannot starve anyone.
        key = p.arrival_time
        if p.kv_bytes > 0:
            # Scale the boost by cache footprint: recomputing a large context
            # is far more expensive than a small one, so cached large-context
            # requests get more urgency. Clamped to [0.35x, 2x] of base boost.
            scale = p.kv_bytes / PARAMS["kv_ref_bytes"]
            if scale < 0.35:
                scale = 0.35
            elif scale > 2.0:
                scale = 2.0
            boost = PARAMS["cache_boost"] * scale
            # Damp the boost for very large contexts: a huge cached request
            # that jumps ahead of many small ones stalls them (its prefill/
            # memory footprint blocks the queue). Divide by (1 + excess).
            if scale > 1.0:
                boost = boost / (1.0 + (scale - 1.0) * 1.5)
            # Long preceding tools put the cache at higher eviction risk;
            # scale the boost by observed tool length for those requests.
            if p.last_tool in ("run_tests", "install", "bash"):
                boost += PARAMS["long_tool_boost"]
            # Under memory pressure, cached requests should start sooner.
            if s.gpu_total_bytes > 0:
                free_frac = s.gpu_free_bytes / s.gpu_total_bytes
                if free_frac < PARAMS["pressure_frac"]:
                    boost += PARAMS["pressure_boost"]
            key -= boost
        return key
