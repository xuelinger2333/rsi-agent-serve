"""Continuum 风格：按工具预测时长定存活时间，按任务先来后服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
"""

PARAMS = {'default_ttl': 5.0,
 'max_ttl': 60.0,
 'protect_on_arrival': True,
 'aging': 0.15,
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
        # FCFS by task arrival, with a mild aging bonus for tasks that have
        # already consumed little GPU service relative to their wait so far.
        wait = max(0.0, s.now - p.arrival_time)
        aging = PARAMS["aging"] * (wait - p.attained_service)
        # Bounded bonus for requests that have queued a while AND hold a large
        # context (expensive to recompute). The context component is scaled by
        # memory pressure so that big-context requests are favored precisely
        # when the GPU is full and recompute is most likely.
        queued = max(0.0, s.now - p.enqueue_time)
        wait_bonus = min(1.0, queued / 20.0)
        pressure = 1.0 - (s.gpu_free_bytes / max(1.0, s.gpu_total_bytes))
        pressure = max(0.0, min(1.0, pressure))
        ctx_bonus = min(1.0, p.context_tokens / 40000.0) * (0.5 + pressure)
        bonus = wait_bonus * ctx_bonus
        return p.arrival_time - aging - bonus
