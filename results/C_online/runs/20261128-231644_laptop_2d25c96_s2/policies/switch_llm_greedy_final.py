"""Continuum 风格：按工具预测时长定存活时间，按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
priority 在 arrival_time 上叠加一个按工具历史预测的剩余工作量，避免长工具任务长期霸占队头。
"""

PARAMS = {'default_ttl': 5.0,
 'max_ttl': 60.0,
 'protect_on_arrival': True,
 'ttl_by_tool': {'bash': 7.892,
                 'edit': 0.165,
                 'grep': 0.601,
                 'install': 0.0,
                 'read_file': 0.144,
                 'run_tests': 84.468,
                 'web_search': 14.0},
 'tool_cost': {'bash': 3.0,
               'edit': 0.13,
               'grep': 0.4,
               'install': 29.0,
               'read_file': 0.1,
               'run_tests': 40.0}}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        # 预测该任务接下来还要花多少时间（工具耗时 + 预填充耗时）。
        cost = PARAMS["tool_cost"].get(p.last_tool, 1.0)
        prefill = p.context_tokens / 6000.0
        return p.arrival_time + 1.0 * cost + 0.5 * prefill
