"""参数化策略族：随机搜索基线和“搜索面是否平坦”的检查都从这里抽样。"""

PARAMS = {
    "ttl_by_tool": {},          # 工具名 -> 存活秒数，0 表示不保留
    "default_ttl": 5.0,
    "long_args_len": 0,         # 参数长度超过它的调用，ttl 乘以 long_args_scale；0 表示不区分
    "long_args_scale": 1.0,
    "max_protect_tokens": 0,    # 上下文超过它就不钉住；0 表示不限制
    "arrival_action": "protect",
    "prio_mode": "prog_fcfs",   # req_fcfs | prog_fcfs | las | short_context
    "quantum": 10.0,
}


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
