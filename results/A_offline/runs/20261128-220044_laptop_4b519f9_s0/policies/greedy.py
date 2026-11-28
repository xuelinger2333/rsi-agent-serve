"""Continuum 风格：按工具预测时长定存活时间，按任务先来后到服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
priority 保持 FCFS，但对排队过久的任务给一个大幅提前，避免饿死。
on_turn_complete 时，若 GPU 显存紧张，则把长 ttl 按显存压力收缩，避免超大 run_tests 缓存长期占坑。
"""

PARAMS = {'default_ttl': 5.0,
 'max_ttl': 60.0,
 'protect_on_arrival': True,
 'ttl_by_tool': {'bash': 7.892,
                 'edit': 0.165,
                 'grep': 0.601,
                 'install': 29.226,
                 'read_file': 0.144,
                 'run_tests': 84.468},
 'starve_threshold': 180.0,
 'pressure_ttl_floor': 8.0,
 'kv_budget_bytes': 6.0 * 1024 * 1024 * 1024,
 'large_ctx_frac': 0.10}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        # 显存压力大时收缩长 ttl（尤其是 run_tests），让大缓存不至于长期钉住。
        free_frac = s.gpu_free_bytes / float(s.gpu_total_bytes) if s.gpu_total_bytes else 1.0
        if free_frac < 0.15 and ttl > PARAMS["pressure_ttl_floor"]:
            scale = max(0.25, free_frac / 0.15)
            ttl = max(PARAMS["pressure_ttl_floor"], ttl * scale)
        # 该程序自身缓存占 KV 预算比例大时（大上下文），进一步收缩 ttl，
        # 避免单个大缓存长期占坑挡住其他请求。
        own_frac = p.kv_bytes / float(PARAMS["kv_budget_bytes"])
        if own_frac > PARAMS["large_ctx_frac"]:
            own_scale = PARAMS["large_ctx_frac"] / own_frac
            ttl = max(PARAMS["pressure_ttl_floor"], ttl * own_scale)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        wait = s.now - p.enqueue_time
        if wait > PARAMS["starve_threshold"]:
            # Very long waiters jump ahead of everyone still on FCFS.
            return p.arrival_time - 1e6
        return p.arrival_time
