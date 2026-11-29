"""Continuum 风格：按工具预测时长定存活时间，按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
"""

PARAMS = {'default_ttl': 24.92831971363967,
 'max_ttl': 127.54501165089926,
 'protect_on_arrival': True,
 'ttl_by_tool': {'bash': 24.605,
                 'edit': 0.316,
                 'grep': 1.613,
                 'install': 43.73,
                 'read_file': 0.286,
                 'run_tests': 262.947}}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if p.last_tool == "run_tests":
            seen = [d for (n, d) in p.tool_history if n == "run_tests"]
            if seen:
                ttl = min(ttl, max(seen) * 1.5 + 2.0)
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        return (p.arrival_time
                - min(p.context_tokens, 20000) * 1e-4
                - min(p.kv_bytes, 200000000) * 1e-9
                - min(p.kv_bytes, 200000000) * 2e-9)
