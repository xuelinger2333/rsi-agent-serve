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
        if p.last_tool == "run_tests" and p.tool_history:
            durs = [d for (n, d) in p.tool_history if n == "run_tests"]
            if durs:
                avg = sum(durs) / len(durs)
                cap = max(16.82, min(avg * 3.5, ttl))
                ttl = min(ttl, cap)
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        bias = 0.0
        if p.tool_history:
            last = p.tool_history[-1][0]
            if last in ("edit", "read_file", "grep"):
                bias = -2.0
            elif last in ("run_tests", "install"):
                bias = 2.0
        if p.tool_history:
            bd = [d for (n, d) in p.tool_history if n == "bash"]
            if bd:
                ab = sum(bd) / len(bd)
                if ab < 1.0:
                    bias -= 1.0
        svc = p.attained_service
        fair = -0.5 * min(svc, 200.0) / 200.0
        waited = s.now - p.enqueue_time
        starve = -0.02 * min(max(waited, 0.0), 60.0)
        return p.arrival_time + bias + fair + starve
