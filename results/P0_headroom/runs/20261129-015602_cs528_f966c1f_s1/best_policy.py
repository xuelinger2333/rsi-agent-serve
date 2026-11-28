"""Continuum 风格：按工具预测时长定存活时间，按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
"""

PARAMS = {'default_ttl': 3.5207425840169724,
 'max_ttl': 55.352088053294516,
 'protect_on_arrival': True,
 'ttl_by_tool': {'bash': 23.939,
                 'edit': 0.509,
                 'grep': 1.798,
                 'install': 86.44,
                 'read_file': 0.455,
                 'run_tests': 297.291}}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        return p.arrival_time
