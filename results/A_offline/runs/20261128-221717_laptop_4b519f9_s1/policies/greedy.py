"""Continuum 风格：按工具预测时长定存活时间，按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
在内存压力大（队列长且显存紧张）时，按显存空闲比例连续缩短长时间工具的存活时间，
避免长测试缓存长期占住显存，同时内存充裕时保留完整 ttl。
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
 'long_tools': ('bash', 'run_tests', 'install'),
 'pressure_queue': 8,
 'pressure_free_frac': 0.15,
 'min_ttl_scale': 0.35}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        if p.last_tool in PARAMS["long_tools"]:
            total = s.gpu_total_bytes or 1
            free_frac = s.gpu_free_bytes / total
            if s.queue_len >= PARAMS["pressure_queue"] and free_frac < PARAMS["pressure_free_frac"]:
                # 连续缩放：空闲越少缩得越狠，下限 min_ttl_scale
                ratio = free_frac / PARAMS["pressure_free_frac"]
                scale = PARAMS["min_ttl_scale"] + (1.0 - PARAMS["min_ttl_scale"]) * ratio
                if p.last_tool == "bash":
                    # bash 在压力下命中率明显下滑，缩短其 ttl 释放显存
                    scale *= 0.6
                ttl *= scale
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        return p.arrival_time
