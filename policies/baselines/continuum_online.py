"""Continuum 的在线版本（阶段 B 的人写对照）：每类工具的耗时分布在 stats 里实时更新。

需要 stats 跨调用保留；stats 被关掉时退化成对所有工具用 default_ttl。
"""

PARAMS = {"quantile": 0.9, "scale": 1.0, "default_ttl": 5.0, "max_ttl": 60.0, "window": 50,
          "protect_on_arrival": True}


class Policy:
    def on_turn_complete(self, p, s):
        hist = s.stats.get(p.last_tool)
        if hist and len(hist) >= 3:
            xs = sorted(hist)
            ttl = xs[min(len(xs) - 1, int(PARAMS["quantile"] * len(xs)))] * PARAMS["scale"]
        else:
            ttl = PARAMS["default_ttl"]
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        if p.tool_history:
            tool, dur = p.tool_history[-1]
            hist = s.stats.setdefault(tool, [])
            hist.append(dur)
            if len(hist) > PARAMS["window"]:
                del hist[0]
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        return p.arrival_time
