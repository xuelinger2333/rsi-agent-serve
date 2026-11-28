"""Continuum 风格：按工具预测时长定存活时间，按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
长工具（run_tests/install）的 ttl 超过 max_ttl 时，按当前 GPU 空闲比例缩放，内存紧张时缩短保护。
队列越长，长工具保护再进一步缩短，避免钉住内存阻塞排队请求。
"""

PARAMS = {'default_ttl': 5.0,
 'max_ttl': 8.0,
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
        if ttl <= 0:
            return ("release", 0.0)
        if ttl > PARAMS["max_ttl"]:
            # 按 GPU 空闲比例缩放长工具保护时长：内存越紧保护越短
            frac = 0.0
            if s.gpu_total_bytes > 0:
                frac = s.gpu_free_bytes / s.gpu_total_bytes
            if frac < 0.0:
                frac = 0.0
            if frac > 1.0:
                frac = 1.0
            # 队列压力越大，长工具保护再缩短，避免钉住内存阻塞排队请求
            pressure = 1.0 / (1.0 + 0.15 * s.queue_len)
            ttl = PARAMS["max_ttl"] * frac * pressure
            if ttl <= 0.0:
                return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        # 缓存仍在显存中的请求优先，避免其缓存被换出后重算；
        # 同类内先放小上下文的请求，减少大请求对显存与队列的阻塞。
        ctx = p.context_tokens
        if p.kv_bytes > 0:
            return -1e6 + ctx
        return p.arrival_time + ctx * 1e-6
