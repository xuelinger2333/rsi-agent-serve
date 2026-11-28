"""Continuum 风格：按工具预测时长定存活时间，按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
"""

PARAMS = {'default_ttl': 5.0,
 'max_ttl': 60.0,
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
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        # Under load, long-tool pins (run_tests/install) block memory that other
        # queued requests need. Instead of always releasing, give them a short
        # capped pin scaled by free memory: bridge the gap when memory allows,
        # release when it is tight.
        if p.last_tool in ("run_tests", "install") and s.queue_len >= 2:
            free_frac = s.gpu_free_bytes / max(1.0, s.gpu_total_bytes)
            if free_frac < 0.05:
                return ("release", 0.0)
            cap = 4.0 * free_frac
            return ("protect", min(ttl, cap))
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        # FCFS base, but under load prefer requests whose KV cache is still
        # resident (kv_bytes > 0) since they skip a full prefill. The boost
        # decays smoothly from 140s down to 0 over a 45s window, so cache-
        # resident requests age back into pure FCFS gradually, preventing
        # starvation while still rewarding cheap-to-serve requests.
        base = p.arrival_time
        queued = s.now - p.enqueue_time
        if queued >= 45.0:
            return base  # aged: pure FCFS, guaranteed fairness
        if s.queue_len >= 3 and p.kv_bytes > 0:
            boost = 140.0 * (1.0 - queued / 45.0)
            return base - boost
        return base
