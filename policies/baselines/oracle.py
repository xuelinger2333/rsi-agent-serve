"""理想策略：事先知道刚触发的工具要跑多久（p.oracle_tool_time，只有它能看到）。

耗时不超过 max_hold 的工具，把缓存正好钉到工具返回；更久的直接交给 LRU。
它有信息优势，但决策规则仍是人写的启发式，所以是“知情参考线”，不是数学上的最优。
"""

PARAMS = {"max_hold": 20.0, "slack": 0.05, "prio_mode": "prog_fcfs", "quantum": 10.0,
          "protect_on_arrival": True}


class Policy:
    def on_turn_complete(self, p, s):
        d = p.oracle_tool_time
        if d is None or d > PARAMS["max_hold"]:
            return ("release", 0.0)
        return ("protect", d + PARAMS["slack"])

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        if PARAMS["prio_mode"] == "las":
            return int(p.attained_service // PARAMS["quantum"])
        return p.arrival_time
