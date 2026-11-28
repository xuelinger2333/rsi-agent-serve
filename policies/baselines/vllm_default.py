"""默认 vLLM：调用结束后缓存即可被挤掉，按请求先来先服务。下界。"""


class Policy:
    def on_turn_complete(self, p, s):
        return ("release", 0.0)

    def on_turn_arrival(self, p, s):
        return "none"

    def priority(self, p, s):
        return p.enqueue_time
