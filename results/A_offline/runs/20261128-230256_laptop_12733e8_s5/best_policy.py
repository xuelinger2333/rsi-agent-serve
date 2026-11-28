"""Continuum 风格：按工具预测时长定存活时间，按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
run_tests 时长尾部很重（p90=84s, p99=241s），硬 pin 会在高负载下长期占用内存；
因此在内存紧张时对长工具改为 release（可被 LRU 驱逐），内存充裕时仍完整保护。
run_tests 的 TTL 取 p50 附近（17s）而非 p75，因为尾部 pin 收益低而占内存代价高。
priority 在 FCFS 上叠加一个按预填充代价缩放的优惠：cache-cold 且上下文大的请求
要重算整段上下文，排在后面代价更高，因此让 cold 请求按其预填充时间被“推后”，
等价于让 cache-warm 请求优先，减少排队期间的重复预填充。
"""

PARAMS = {'default_ttl': 5.0,
 'max_ttl': 60.0,
 'protect_on_arrival': True,
 'ttl_by_tool': {'bash': 7.892,
                 'edit': 0.165,
                 'grep': 0.601,
                 'install': 29.226,
                 'read_file': 0.144,
                 'run_tests': 17.0},
 'long_tools': ('run_tests', 'install'),
 'free_frac_for_long': 0.25,
 'prefill_tok_per_s': 6000.0,
 'cold_penalty_frac': 0.5,
 'kv_bytes_per_token': 57344}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        if p.last_tool in PARAMS["long_tools"]:
            free_frac = s.gpu_free_bytes / s.gpu_total_bytes if s.gpu_total_bytes else 0.0
            if free_frac < PARAMS["free_frac_for_long"]:
                return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        # FCFS by task arrival. Cache-cold requests must re-prefill their whole
        # context; push them back proportionally to that prefill cost so
        # cache-warm requests start first and avoid duplicate prefill. But if the
        # cold request's context cannot fit in free memory anyway, it will wait
        # regardless, so cap the penalty to avoid starving large cold requests.
        if p.kv_bytes > 0:
            return p.arrival_time
        prefill_s = p.context_tokens / PARAMS["prefill_tok_per_s"]
        penalty = PARAMS["cold_penalty_frac"] * prefill_s
        need = p.context_tokens * PARAMS["kv_bytes_per_token"]
        if need > s.gpu_free_bytes:
            penalty = 0.0
        return p.arrival_time + penalty
