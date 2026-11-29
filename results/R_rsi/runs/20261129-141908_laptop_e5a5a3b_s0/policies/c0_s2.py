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
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        # FCFS by task arrival, small context tiebreak. Long-waiting tasks
        # whose cache is resident get a mild age boost so they can resume
        # cheaply instead of waiting behind fresh arrivals.
        base = p.arrival_time + 1e-3 * p.context_tokens
        waited = s.now - p.arrival_time
        if p.kv_bytes > 0 and waited > 30.0:
            base -= 0.05 * (waited - 30.0)
        return base
