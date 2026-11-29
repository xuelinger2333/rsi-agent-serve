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
                 'run_tests': 217.751}}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if p.last_tool == "run_tests":
            obs = [d for (t, d) in p.tool_history if t == "run_tests"]
            if obs:
                obs.sort()
                med = obs[len(obs) // 2]
                ttl = min(ttl, max(2.0 * med, 16.82))
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        return p.arrival_time
