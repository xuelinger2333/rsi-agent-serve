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

    _FAST_TOOLS = ("read_file", "edit", "grep")

    def priority(self, p, s):
        # Age by queue wait so nothing starves; otherwise favor programs whose
        # next turn is likely cheap to complete (fast preceding tool => likely
        # cache still warm and short remaining work), measured against arrival.
        wait = s.now - p.enqueue_time
        base = p.arrival_time
        if p.last_tool in self._FAST_TOOLS and p.turn_index > 0:
            base -= 2.0
        # Strong aging: after ~30s of waiting, priority dominates.
        return base - 0.05 * wait
