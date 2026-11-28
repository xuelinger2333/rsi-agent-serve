"""固定存活时间：所有工具统一保留 N 秒，按任务先来先服务。最简单的工具感知策略。"""

PARAMS = {"ttl": 10.0, "protect_on_arrival": True}


class Policy:
    def on_turn_complete(self, p, s):
        return ("protect", PARAMS["ttl"])

    def on_turn_arrival(self, p, s):
        return "protect" if PARAMS["protect_on_arrival"] else "none"

    def priority(self, p, s):
        return p.arrival_time
