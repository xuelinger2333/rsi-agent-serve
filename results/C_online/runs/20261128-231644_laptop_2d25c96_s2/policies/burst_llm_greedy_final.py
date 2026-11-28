"""Continuum 风格：按工具预测时长定存活时间，按任务先来后到服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
在显存吃紧时，对长工具（run_tests/install）直接释放（不保护），避免长时间占用 KV 阻塞其他程序；
显存宽裕时仍按预测时长保护。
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
 'long_tools': ('run_tests', 'install'),
 'pressure_frac': 0.85,
 'pressure_cap': 20.0}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        if p.last_tool in PARAMS["long_tools"] and s.gpu_total_bytes > 0:
            used = s.gpu_total_bytes - s.gpu_free_bytes
            if used >= PARAMS["pressure_frac"] * s.gpu_total_bytes:
                # 显存吃紧：长工具不再占住显存，交给引擎按 LRU 回收
                return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        return p.arrival_time
