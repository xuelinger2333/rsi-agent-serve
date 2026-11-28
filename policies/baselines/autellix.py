"""Autellix 式调度：按任务已用的服务时间分级，用得少的先运行；不主动保留缓存。"""

PARAMS = {"quantum": 10.0}


class Policy:
    def on_turn_complete(self, p, s):
        return ("release", 0.0)

    def on_turn_arrival(self, p, s):
        return "none"

    def priority(self, p, s):
        return int(p.attained_service // PARAMS["quantum"])
