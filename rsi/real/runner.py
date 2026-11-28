"""在真机上回放一份负载：策略的三个钩子、排队、显存记账都沿用模拟器的代码，只把“时间怎么走”换成真的。

  * 模型调用真的发给本地 vLLM（token 数与 trace 一致），工具耗时用真实等待代替。
  * 准入控制在客户端：只有记账认为放得下的请求才发给引擎，所以引擎内部不排队。
  * 引擎没有“钉住缓存”的接口，也分不清哪些缓存还有用：它把释放的块排成一队，先释放的先被覆盖，
    不管那是一个还在等工具的任务，还是一个早已结束的任务。
    touch=True（默认）时，客户端维护这支队伍的镜像；一个新请求要覆盖的块里如果有记账认为应该保留的
    上下文，就先对它发一个只出 1 个 token 的请求，让引擎把它重新排到队尾（“刷新”），再发新请求。
    这是在不改引擎的前提下对“钉住/按策略淘汰”的近似实现，刷新的次数和耗时都记录下来。
    touch=False 时不做刷新，引擎按自己的顺序淘汰，用来衡量两者的差别。
  * 每次调用都记录“记账认为命中 / 引擎实际命中”的 token 数。
"""
from __future__ import annotations

import heapq
import queue
import random
import threading
import time

from rsi.real.client import Engine, random_tokens
from rsi.sim.engine import ARRIVE, TOOL_DONE, PolicyError, Simulator


class RealRunner(Simulator):
    def __init__(self, workload, calib, policy, *, engine: Engine | None = None, seed: int = 0,
                 wall_limit: float = float("inf"), progress=None, touch: bool = True, **kw):
        super().__init__(workload, calib, policy, **kw)
        self.engine = engine or Engine()
        self.touch = touch
        self.bs = 16
        blocks = int(self.engine.metrics().get("cfg_num_gpu_blocks") or self.budget // self.kv // self.bs)
        self.fq: list[list] = [[None, blocks]]      # 引擎空闲块队列的镜像：[[上下文所属任务或 None, 块数], ...]
        self.n_touch = 0
        self.rng = random.Random(f"real-{seed}-{time.time_ns()}")   # 每次回放都用新 token，不吃上一次的缓存
        self.wall_limit = wall_limit
        self.progress = progress
        self.done_q: queue.Queue = queue.Queue()
        self.ctx_ids: dict[int, list[int]] = {}
        self.turn_log: list[dict] = []
        self.inflight = 0

    def _set_res(self, p, tokens: int) -> None:
        super()._set_res(p, tokens)
        if tokens == 0:                 # 记账丢弃了这份缓存：镜像里把它标成无主，不再刷新
            for seg in self.fq:
                if seg[0] == p.idx:
                    seg[0] = None

    def _mirror_start(self, p, reuse_tokens: int, total_tokens: int) -> list[int]:
        """请求启动时更新镜像，返回需要先刷新的任务序号。"""
        fq = self.fq
        used = 0
        for i, seg in enumerate(fq):
            if seg[0] == p.idx:
                used = min(seg[1], reuse_tokens // self.bs)
                seg[0] = None               # 没复用的部分留在原位，成为无主的块
                seg[1] -= used
                if seg[1] == 0:
                    fq.pop(i)
                break
        need = -(-total_tokens // self.bs) - used
        owners = []
        if self.touch:
            acc = 0
            for seg in fq:
                if acc >= need:
                    break
                if seg[0] is None:
                    acc += seg[1]
                else:
                    owners.append(seg[0])
            for o in owners:
                for i, seg in enumerate(fq):
                    if seg[0] == o:
                        fq.append(fq.pop(i))
                        break
        while need > 0 and fq:
            seg = fq[0]
            take = min(need, seg[1])
            seg[1] -= take
            need -= take
            if seg[1] == 0:
                fq.pop(0)
        return owners

    def _try_start(self, p, force: bool) -> bool:
        if not super()._try_start(p, force):
            return False
        tin, tout, prefix, _, _, _ = p.turns[p.k]
        prev = self.ctx_ids.get(p.idx, [])
        reuse = min(prefix, len(prev))
        prompt = prev[:reuse] + random_tokens(self.rng, tin - reuse)
        owners = self._mirror_start(p, tin - p.uncached, tin + tout)
        touches = [self.ctx_ids[o] for o in owners if o in self.ctx_ids]
        self.n_touch += len(touches)
        meta = {"task": p.task_id, "turn": p.k, "in": tin, "out": tout, "prefix": prefix,
                "model_cached": tin - p.uncached, "start": self.now, "wait": self.now - p.enq,
                "n_running": len(self.running), "touches": len(touches)}
        self.inflight += 1

        def work():
            try:
                t = time.perf_counter()
                if touches:
                    th = [threading.Thread(target=self.engine.complete, args=(c, 1), daemon=True) for c in touches]
                    for x in th:
                        x.start()
                    for x in th:
                        x.join()
                meta["touch_time"] = time.perf_counter() - t
                r = self.engine.complete(prompt, tout)
                self.done_q.put((p, prompt, meta, r, None))
            except Exception as e:      # noqa: BLE001
                self.done_q.put((p, prompt, meta, None, e))

        threading.Thread(target=work, daemon=True).start()
        return True

    def _finish(self, item) -> None:
        p, prompt, meta, r, err = item
        self.inflight -= 1
        if err is not None:
            raise RuntimeError(f"engine call failed for {meta['task']} turn {meta['turn']}: {err}")
        self.ctx_ids[p.idx] = prompt + r["token_ids"]
        meta.update(ttft=r["ttft"], total=r["total"], real_cached=r["cached_tokens"])
        self.turn_log.append(meta)
        # 模拟器在 prefill 结束时记的两项统计，这里用首 token 时间补上
        self.n_prefill -= 1
        p.in_prefill = False
        self.prefill_time += r["ttft"]
        if p.uncached > 0:
            self.recompute_time += r["ttft"] * p.recomputed / p.uncached
        last = p.k == len(p.turns) - 1
        self._turn_complete(p)
        self.fq.append([None if last else p.idx, -(-len(self.ctx_ids[p.idx]) // self.bs)])
        if last:
            self.ctx_ids.pop(p.idx, None)
            if self.progress:
                self.progress(sum(1 for q in self.progs if q.state == 4), len(self.progs), self.now)

    def run(self) -> dict:
        for p in self.progs:
            self._push(p.arrival, ARRIVE, p)
        heap = self.heap
        t_start = time.perf_counter()
        last = 0.0
        while heap or self.running or self.queue:
            timeout = None
            if heap:
                timeout = max(0.0, heap[0][0] - (time.perf_counter() - t_start))
            try:
                item = self.done_q.get(timeout=timeout) if (timeout is None or timeout > 0) else self.done_q.get_nowait()
            except queue.Empty:
                item = None
            self.now = time.perf_counter() - t_start
            self.mem_integral += self.used * (self.now - last)
            last = self.now
            if self.used > self.mem_peak:
                self.mem_peak = self.used
            if self.now > self.wall_limit:
                raise PolicyError(f"collapse: wall time exceeded {self.wall_limit:.0f}s with unfinished tasks")
            while item is not None:
                self._finish(item)
                try:
                    item = self.done_q.get_nowait()
                except queue.Empty:
                    item = None
            while heap and heap[0][0] <= self.now:
                _, _, kind, idx = heapq.heappop(heap)
                p = self.progs[idx]
                if kind == ARRIVE:
                    self._enqueue(p)
                elif kind == TOOL_DONE:
                    self._tool_done(p)
            self._schedule()
        m = self._metrics()
        tl = self.turn_log
        mc = sum(t["model_cached"] for t in tl)
        rc = sum(t["real_cached"] for t in tl)
        # 记账认为命中但引擎已经淘汰的 token（钉不住的部分），以及反过来的
        lost = sum(max(0, t["model_cached"] - t["real_cached"]) for t in tl)
        extra = sum(max(0, t["real_cached"] - t["model_cached"]) for t in tl)
        m["real"] = {"turns": len(tl), "model_cached_tokens": mc, "real_cached_tokens": rc,
                     "cached_lost_share": lost / mc if mc else 0.0,
                     "cached_extra_share": extra / max(1, sum(t["in"] for t in tl)),
                     "ttft_mean": sum(t["ttft"] for t in tl) / len(tl),
                     "call_mean": sum(t["total"] for t in tl) / len(tl),
                     "touch": self.touch, "touches": self.n_touch,
                     "touch_time_total": sum(t.get("touch_time", 0.0) for t in tl)}
        return m
