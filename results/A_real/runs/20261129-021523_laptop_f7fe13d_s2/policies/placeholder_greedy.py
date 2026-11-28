"""Continuum 风格：按工具预测时长定存活时间，按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
在系统拥塞（队列长或显存紧张）时，长工具按 p75 时长封顶保护窗口，避免长测试钉住显存拖垮整体。
优先级：缓存命中给有限折扣，重算成本（上下文大小）计入，尾部用到达时间兜底。
"""

PARAMS = {'default_ttl': 5.0,
 'max_ttl': 60.0,
 'protect_on_arrival': True,
 'ttl_by_tool': {'bash': 9.5,
                 'edit': 0.4,
                 'grep': 1.2,
                 'install': 29.226,
                 'read_file': 0.35,
                 'run_tests': 84.468},
 # 拥塞时用于封顶长工具保护窗口的 p75 时长
 'p75_by_tool': {'bash': 1.02,
                 'install': 29.226,
                 'run_tests': 40.05}}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        # 拥塞感知：长 ttl 在队列长/显存紧张时按压力缩短，避免长工具钉住显存。
        if ttl > 10.0:
            pressure = 0.0
            if s.queue_len > 0:
                pressure += min(1.0, s.queue_len / 16.0)
            if s.gpu_total_bytes > 0:
                free_frac = s.gpu_free_bytes / s.gpu_total_bytes
                if free_frac < 0.2:
                    pressure = max(pressure, 1.0 - free_frac / 0.2)
            if pressure > 0.0:
                # 拥塞时用 p75 时长封顶，未拥塞时保留原 ttl（p90+），两者取较小值。
                p75 = PARAMS["p75_by_tool"].get(p.last_tool, ttl)
                cap = p75 + (ttl - p75) * (1.0 - pressure)
                if cap < ttl:
                    ttl = cap
                if ttl < 2.0:
                    ttl = 2.0
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        # 缓存命中折扣按上下文大小缩放：大上下文命中的重算代价最高，优先保留其缓存优势；
        # 小上下文命中不再无脑压过大上下文请求。再按上下文小者先跑，尾部到达时间兜底。
        if p.kv_bytes > 0:
            cache_disc = 0.0
        else:
            cache_disc = 1.0
        # 已在队列等待较久（工具即将返回）的命中请求小幅提前，尽快释放 KV 槽位。
        wait_boost = 0.0
        if p.kv_bytes > 0 and p.enqueue_time > 0:
            waited = s.now - p.enqueue_time
            if waited > 0:
                wait_boost = min(3000.0, waited * 50.0)
        # 未命中缓存：按上下文大小给出有界的预填充成本惩罚，避免超大上下文空缓存请求
        # 挤占便宜且已命中的工作；惩罚封顶，防止大请求被无限推后。
        miss_penalty = 0.0
        if p.kv_bytes <= 0:
            miss_penalty = min(3000.0, p.context_tokens * 0.5)
            # 冷缓存且来自短工具的返回：工具等得便宜，多等一会儿也无妨，小幅额外后置，
            # 把先跑的机会让给冷缓存长工具返回（重算代价高、且工具已等很久）。
            if p.last_tool in ('read_file', 'edit', 'grep'):
                miss_penalty += 800.0
            # 内存紧张时进一步放大冷缓存大上下文的惩罚（有界），避免冷的大请求抢占
            # 便宜且已缓存的工作；无压力时惩罚不变，保持 FCFS 主导。
            if s.gpu_total_bytes > 0:
                free_frac = s.gpu_free_bytes / s.gpu_total_bytes
                if free_frac < 0.2:
                    press = 1.0 - free_frac / 0.2
                    miss_penalty += min(2000.0, p.context_tokens * 0.5 * press)
        return (cache_disc * (5000.0 + p.context_tokens)
                + p.context_tokens
                + miss_penalty
                - p.attained_service * 100.0
                - wait_boost
                + p.arrival_time)
