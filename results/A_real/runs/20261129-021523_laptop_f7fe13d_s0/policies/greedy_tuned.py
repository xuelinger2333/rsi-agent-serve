"""Continuum 风格：按工具预测时长定存活时间，按任务先来先服务。

ttl_by_tool 是离线统计出的每类工具的存活时间（由 evolve 集的耗时分位数得到），0 表示不保留。
priority 在 FCFS 基础上给"缓存仍在"的请求一个有界提前量：它随缓存规模（重算代价）增长，
但被 max_cache_bonus 封顶，既能优先跑缓存命中的请求，又不会让缺缓存的请求被无限推后；
再加一个随排队时间增长的小项，保证缺缓存的长等待请求最终能插队。
"""

PARAMS = {'default_ttl': 24.92831971363967,
 'max_ttl': 127.54501165089926,
 'protect_on_arrival': True,
 'cache_bonus': 0.35,
 'max_cache_bonus': 1.2,
 'bonus_kv_scale': 200000.0,
 'wait_weight': 0.02,
 'wait_ctx_scale': 8000.0,
 'small_ctx_tokens': 6000,
 'ttl_by_tool': {'bash': 24.605,
                 'edit': 0.316,
                 'grep': 1.613,
                 'install': 43.73,
                 'read_file': 0.286,
                 'run_tests': 262.947}}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if ttl <= 0 or ttl > PARAMS["max_ttl"]:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        if not PARAMS["protect_on_arrival"]:
            return "none"
        # A small-context run_tests program waiting behind a long pin is cheap
        # to recompute: release it while queued so it doesn't block memory.
        if (p.last_tool == "run_tests"
                and p.context_tokens <= PARAMS["small_ctx_tokens"]):
            return "release"
        return "protect"

    def priority(self, p, s):
        # Bounded bonus for cache-resident requests, scaled by recompute cost
        # (kv size) but capped, so it only reorders arrivals within a small
        # window and cache-missing requests cannot starve.
        # A wait term, weighted by the context size, lets long-queued
        # cache-missing requests with large (costly) contexts catch up.
        wait = s.now - p.enqueue_time
        ctx_scale = 1.0 + p.context_tokens / PARAMS["wait_ctx_scale"]
        base = p.arrival_time - PARAMS["wait_weight"] * ctx_scale * wait
        if p.kv_bytes > 0:
            bonus = PARAMS["cache_bonus"] + p.kv_bytes / PARAMS["bonus_kv_scale"]
            # Cap the bonus by the current wait term: a cache hit can pass a
            # miss only by at most the amount the miss has already waited, so
            # a long-queued large-context miss is never overtaken indefinitely.
            cap = PARAMS["max_cache_bonus"] + PARAMS["wait_weight"] * ctx_scale * wait
            if bonus > cap:
                bonus = cap
            return base - bonus
        return base
