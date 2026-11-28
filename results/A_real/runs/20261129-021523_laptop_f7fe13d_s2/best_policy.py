"""Continuum 风格：按工具预测时长定存活时间，按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
priority 在 FCFS 基础上给"上下文已完全驻留/可立即装下"的请求一个很小的提前量，
让低代价请求先跑，减少无谓的 prefill 抢占。
"""

PARAMS = {'default_ttl': 21.65450054908982,
 'max_ttl': 27.462679304974763,
 'protect_on_arrival': True,
 'ttl_by_tool': {'bash': 22.721,
                 'edit': 0.432,
                 'grep': 1.699,
                 'install': 68.304,
                 'read_file': 0.388,
                 'run_tests': 317.448},
 'fit_boost': 0.75,
 'short_tools': ('edit', 'read_file', 'grep'),
 'short_boost': 0.75,
 'resident_scale': 0.00006}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        # run_tests：用本程序历史上 run_tests 的实际耗时中位数来缩放 ttl，
        # 历史偏短的测试不必长时间钉住缓存；无历史时退回常数 ttl。
        if p.last_tool == "run_tests":
            hist = [sec for (name, sec) in p.tool_history if name == "run_tests"]
            if hist:
                hist_sorted = sorted(hist)
                med = hist_sorted[len(hist_sorted) // 2]
                # 大约覆盖到中位数的 2 倍，夹在 [1, 常量 ttl] 之间
                ttl = max(1.0, min(ttl, med * 2.0))
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        base = p.arrival_time
        # 小提前量：缓存已在显存中，或当前空闲显存足以装下完整上下文 -> 略优先
        need = p.context_tokens * 57344
        if p.kv_bytes >= need or s.gpu_free_bytes >= need:
            base -= PARAMS["fit_boost"]
            # 额外提前量：缓存已驻留且上一个工具很短，回来即用、不用重算
            if p.kv_bytes >= need and p.last_tool in PARAMS["short_tools"]:
                base -= PARAMS["short_boost"]
            # 驻留缓存的额外提前量随上下文规模增长：省下的 prefill 越多越优先
            if p.kv_bytes >= need:
                base -= PARAMS["resident_scale"] * p.context_tokens
        return base
