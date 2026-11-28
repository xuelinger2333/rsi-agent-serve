"""参数化策略族：随机搜索基线和“搜索面是否平坦”的检查都从这里抽样。"""

PARAMS = {'arrival_action': 'protect',
 'default_ttl': 1.055,
 'long_args_len': 160,
 'long_args_scale': 6.444,
 'max_protect_tokens': 0,
 'prio_mode': 'short_context',
 'quantum': 10.0,
 'ttl_by_tool': {'bash': 8.542,
                 'edit': 18.802,
                 'grep': 103.875,
                 'install': 5.609,
                 'read_file': 4.902,
                 'run_tests': 0.119}}


class Policy:
    def on_turn_complete(self, p, s):
        ttl = PARAMS["ttl_by_tool"].get(p.last_tool, PARAMS["default_ttl"])
        if PARAMS["long_args_len"] and p.last_tool_args_len > PARAMS["long_args_len"]:
            ttl *= PARAMS["long_args_scale"]
        if ttl <= 0:
            return ("release", 0.0)
        if PARAMS["max_protect_tokens"] and p.context_tokens > PARAMS["max_protect_tokens"]:
            return ("release", 0.0)
        return ("protect", ttl)

    def on_turn_arrival(self, p, s):
        return PARAMS["arrival_action"]

    def priority(self, p, s):
        mode = PARAMS["prio_mode"]
        if mode == "req_fcfs":
            return p.enqueue_time
        if mode == "las":
            return int(p.attained_service // PARAMS["quantum"])
        if mode == "short_context":
            return p.context_tokens
        return p.arrival_time
