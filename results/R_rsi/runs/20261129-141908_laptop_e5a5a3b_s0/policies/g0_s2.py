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
        if p.last_tool == "run_tests":
            hist = [d for (n, d) in p.tool_history if n == "run_tests"]
            if hist:
                mean = sum(hist) / len(hist)
                ttl = min(ttl, max(20.0, mean))
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        # Prefer already-cached requests slightly: helps avoid recompute stalls.
        # Evicted large contexts are expensive to recompute; prefer them by size.
        bias = 0.0 if p.kv_bytes > 0 else min(3.0, 1.0 + p.context_tokens / 4000.0)
        return p.arrival_time + bias
