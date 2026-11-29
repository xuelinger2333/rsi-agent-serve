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
        # If this program has its own history for this tool, don't over-pin:
        # cap the global TTL by 1.5x the program's max observed latency.
        hist = [d for (n, d) in p.tool_history if n == p.last_tool]
        if hist and p.last_tool in ("run_tests", "install"):
            ttl = min(ttl, 2.5 * max(hist))
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        # Shortest-remaining-work: programs that have done more turns and used
        # less GPU time are likelier to finish soon; start them first to free
        # KV memory quickly. Small arrival term preserves fairness.
        dur = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        pen = 0.0 if p.last_tool in ("run_tests", "install") else min(dur, 20.0) * 0.5
        return p.arrival_time * 0.06 - p.turn_index * 40.0 + p.attained_service * 2.0 + pen
