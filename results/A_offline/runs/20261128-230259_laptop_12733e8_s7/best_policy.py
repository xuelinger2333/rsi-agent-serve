"""Continuum 风格：按工具预测时长定存活时间，主要按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
priority 采用连续分数：主体是到达时间，另有很小的上下文长度 tiebreak，
且在等待时间变长时 tiebreak 收缩，使久等任务回到严格到达顺序，避免被反复插队。
"""

PARAMS = {'default_ttl': 5.0,
 'max_ttl': 60.0,
 'protect_on_arrival': True,
 'protect_arrival_tools': {'edit', 'grep', 'read_file'},
 'fcfs_window': 6.0,
 'pressure_window_scale': 3.0,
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
        if not PARAMS["protect_on_arrival"]:
            return "none"
        if p.last_tool in PARAMS["protect_arrival_tools"]:
            return "protect"
        return "none"

    def priority(self, p, s):
        # 连续 FCFS：到达时间是主体。tiebreak 只在小窗口内起作用，
        # 等待越久收缩越快，久等任务回到严格到达顺序。
        wait = s.now - p.enqueue_time
        w = PARAMS["fcfs_window"]
        # 窗口随等待时间收缩，最低收敛到很小值（近似严格 FCFS）。
        if wait > w:
            w = w * 0.25
        frac = p.context_tokens / (p.context_tokens + 100000.0)
        return p.arrival_time / w + frac
