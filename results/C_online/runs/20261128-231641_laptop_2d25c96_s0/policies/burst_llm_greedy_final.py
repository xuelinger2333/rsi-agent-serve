"""Continuum-style: predict tool duration per tool type, FCFS by task arrival.

ttl_by_tool is the offline per-tool survival time (from the evolve-set duration
quantiles); 0 means no retention. Long-tool TTLs are shortened under memory
pressure so their pins don't block other programs.
"""

PARAMS = {'default_ttl': 5.0,
 'max_ttl': 60.0,
 'protect_on_arrival': True,
 'long_tool_threshold': 10.0,
 'pressure_frac': 0.35,
 'pressure_cap': 20.0,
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
        # Under memory pressure, don't pin long-tool caches for their full TTL:
        # other programs need the memory more than this long-running task needs
        # its cache back (it will likely be evicted anyway and recomputed once).
        if ttl > PARAMS["long_tool_threshold"]:
            free_frac = s.gpu_free_bytes / s.gpu_total_bytes if s.gpu_total_bytes else 1.0
            if free_frac < PARAMS["pressure_frac"]:
                # Scale the cap down as memory tightens: at free_frac=pressure_frac
                # we keep pressure_cap; at free_frac=0 we keep a small fraction.
                scale = free_frac / PARAMS["pressure_frac"]
                ttl = min(ttl, max(1.0, PARAMS["pressure_cap"] * scale))
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        return p.arrival_time
