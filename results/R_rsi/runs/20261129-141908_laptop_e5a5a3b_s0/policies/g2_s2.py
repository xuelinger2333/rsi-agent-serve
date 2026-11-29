"""Continuum 风格：按工具预测时长定存活时间，按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
"""

PARAMS = {'default_ttl': 21.65450054908982,
 'max_ttl': 27.462679304974763,
 'protect_on_arrival': True,
 'ttl_by_tool': {'bash': 22.721,
                 'edit': 0.432,
                 'grep': 1.699,
                 'install': 68.304,
                 'read_file': 0.388,
                 'run_tests': 317.448}}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if p.last_tool in ("run_tests", "install", "bash") and p.tool_history:
            durs = [d for (n, d) in p.tool_history if n == p.last_tool]
            if durs:
                durs.sort()
                med = durs[len(durs) // 2]
                cap = max(med * 2.0, 8.0)
                if p.last_tool in ("run_tests", "install"):
                    cap = min(cap, max(durs[0] * 3.0, 8.0))
                if cap < ttl:
                    ttl = cap
                floor = min(durs[-1] * 1.5, PARAMS["max_ttl"])
                if floor > ttl:
                    ttl = floor
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        if p.last_tool in ("edit", "read_file", "grep") and p.kv_bytes == 0:
            return p.arrival_time - 0.9
        if p.last_tool in ("edit", "read_file", "grep") and p.kv_bytes > 0:
            return p.arrival_time - 0.5
        if p.last_tool in ("run_tests", "install", "bash") and p.kv_bytes > 0:
            return p.arrival_time - 0.75
        return p.arrival_time
