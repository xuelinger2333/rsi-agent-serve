"""离散事件模拟器。

模型：
  * 显存里只有一份 KV 预算。运行中的调用按 (输入+输出) token 预留；工具等待或排队中的任务
    按其保留的缓存 token 占用。
  * 连续批处理，两种引擎模型（由标定文件的 engine_model 字段选）：
      fluid：运行中的请求数为 n 时，每个请求的 decode 速度查标定表；prefill 速度在同时 prefill 的请求
             之间均分；prefill 与 decode 互不影响。这是上真机之前的假设。
      step ：照真机引擎一步一步算。有请求在 prefill 时，每一步所有 decode 中的请求只出 1 个 token，
             prefill 按启动顺序先来先算、每步最多 step_tokens 个 token；这一步的耗时是两部分之和。
             所以 prefill 会挡住所有人的 decode。
    每个请求先 prefill 未命中的 token，再 decode。
  * 缓存只有“在显存”和“已丢弃”两种状态。需要显存时按 LRU 挤掉没被钉住的缓存。
  * 排队：每次调度按 policy.priority 升序扫描队列，能放进显存的就启动（允许越过放不下的）。
  * 死锁保护：没有任何请求在运行、队列非空且都放不下时，强制挤掉被钉住的缓存（计入
    forced_evictions）。

事件：任务到达、调用入队、开始 prefill、开始 decode、调用结束、工具返回、存活时间到期、缓存驱逐。
"""
from __future__ import annotations

import heapq
import math
from time import perf_counter

from rsi.policies.base import ACTIONS, ProgramState, SystemState
from rsi.sim.calibration import Calibration

INF = math.inf
ARRIVE, TOOL_DONE, TTL = 0, 1, 2
S_NEW, S_QUEUED, S_RUNNING, S_TOOL, S_DONE = range(5)


class PolicyError(Exception):
    """策略抛异常或返回值不合法。"""


class SimError(Exception):
    """trace 或配置本身有问题（与策略无关）。"""


class _Prog:
    __slots__ = ("idx", "task_id", "arrival", "turns", "k", "res", "pinned_until", "last_use",
                 "state", "context", "last_tool", "last_args", "history", "attained", "enq",
                 "wait", "start", "prefill_rem", "decode_rem", "in_prefill", "pending",
                 "uncached", "recomputed", "jct", "pos")


def _pct(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    pos = q * (len(sorted_vals) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


class Simulator:
    def __init__(self, workload, calib: Calibration, policy, *, stats_enabled: bool = False,
                 oracle: bool = False, tool_scale=(), max_ttl: float = 3600.0,
                 time_limit: float = INF):
        """workload: [(到达时刻, task 字典)]；tool_scale: [(起始时刻, 工具名或 '*', 倍数)]。"""
        self.cal = calib
        self.kv = calib.kv_bytes_per_token
        self.budget = calib.kv_budget_bytes
        self.dec_rate = calib.decode_table()
        self.max_batch = calib.max_batch
        self.policy = policy
        self.stats_enabled = stats_enabled
        self.stats: dict = {}
        self.oracle = oracle
        self.tool_scale = sorted(tool_scale)
        self.max_ttl = max_ttl
        self.time_limit = time_limit      # 模拟时间超过它就判定策略让系统崩溃，提前终止
        self.progs: list[_Prog] = []
        for i, (t, task) in enumerate(sorted(workload, key=lambda x: x[0])):
            p = _Prog()
            p.idx, p.task_id, p.arrival = i, task["task_id"], float(t)
            p.turns = [(int(x["in_tokens"]), int(x["out_tokens"]), int(x["prefix_len"]), x.get("tool"),
                        int(x.get("tool_args_len") or 0), float(x.get("tool_time") or 0.0))
                       for x in task["turns"]]
            if not p.turns:
                raise SimError(f"task {p.task_id} has no turns")
            for tin, tout, _, _, _, _ in p.turns:
                if (tin + tout) * self.kv > self.budget:
                    raise SimError(f"task {p.task_id}: a single call exceeds the KV budget")
            p.k = 0
            p.res = 0
            p.pinned_until = -INF
            p.last_use = p.arrival
            p.state = S_NEW
            p.context = 0
            p.last_tool, p.last_args, p.history = None, 0, ()
            p.attained = p.enq = p.wait = p.start = 0.0
            p.prefill_rem = p.decode_rem = 0.0
            p.in_prefill = False
            p.pending = None
            p.uncached = p.recomputed = 0
            p.jct = 0.0
            self.progs.append(p)
        self.now = 0.0
        self.used = 0
        self.seq = 0
        self.heap: list = []
        self.queue: list[_Prog] = []
        self.running: list[_Prog] = []
        self.holders: dict[int, _Prog] = {}
        self.n_prefill = 0
        self.call_times: list[float] = []
        # 统计
        self.mem_integral = 0.0
        self.mem_peak = 0
        self.evictions = self.forced_evictions = self.policy_evictions = 0
        self.turns_after_first = self.hits = 0
        self.prefill_tokens = self.recomputed_tokens = 0
        self.recompute_time = self.prefill_time = self.tool_time = 0.0
        self.per_tool: dict[str, list[int]] = {}
        self.events: list | None = None     # 设为 [] 可记录事件日志（在线进化用）

    # ---- 小工具 -------------------------------------------------------------
    def _push(self, t: float, kind: int, p: _Prog) -> None:
        self.seq += 1
        heapq.heappush(self.heap, (t, self.seq, kind, p.idx))

    def _set_res(self, p: _Prog, tokens: int) -> None:
        self.used += (tokens - p.res) * self.kv
        p.res = tokens
        if tokens > 0 and p.state != S_RUNNING:
            self.holders[p.idx] = p
        else:
            self.holders.pop(p.idx, None)

    def _pstate(self, p: _Prog, oracle_time=None) -> ProgramState:
        return ProgramState(p.task_id, p.arrival, p.k, p.context, p.res * self.kv, p.last_tool,
                            p.last_args, p.history, p.attained, p.enq, oracle_time)

    def _sstate(self) -> SystemState:
        return SystemState(self.now, self.budget - self.used, self.budget, len(self.queue),
                           len(self.running), self.stats if self.stats_enabled else {})

    def _call(self, name: str, p: ProgramState, s: SystemState):
        fn = getattr(self.policy, name)
        t0 = perf_counter()
        try:
            r = fn(p, s)
        except Exception as e:
            raise PolicyError(f"{name} raised {type(e).__name__}: {e}") from None
        self.call_times.append(perf_counter() - t0)
        return r

    def _scale(self, tool: str) -> float:
        f = 1.0
        for t0, name, factor in self.tool_scale:
            if t0 <= self.now and name in ("*", tool):
                f = factor
        return f

    # ---- 事件处理 -----------------------------------------------------------
    def _enqueue(self, p: _Prog) -> None:
        p.state = S_QUEUED
        p.enq = self.now
        self.queue.append(p)

    def _tool_done(self, p: _Prog) -> None:
        tool, dur = p.pending
        p.pending = None
        p.history = p.history + ((tool, dur),)
        p.enq = self.now
        act = self._call("on_turn_arrival", self._pstate(p), self._sstate())
        if act not in ACTIONS:
            raise PolicyError(f"on_turn_arrival returned invalid action {act!r}")
        if act == "protect":
            if p.res > 0:
                p.pinned_until = INF
        elif act == "release":
            p.pinned_until = -INF
        elif act == "evict":
            if p.res > 0:
                self.policy_evictions += 1
            self._set_res(p, 0)
        self._enqueue(p)

    def _turn_complete(self, p: _Prog) -> None:
        tin, tout, _, tool, args_len, dur = p.turns[p.k]
        self.running.remove(p)
        p.attained += self.now - p.start
        p.context = tin + tout
        p.k += 1
        p.last_use = self.now
        if p.k == len(p.turns):
            p.state = S_DONE
            self._set_res(p, 0)
            p.jct = self.now - p.arrival
            return
        p.state = S_TOOL
        self._set_res(p, p.context)
        dur *= self._scale(tool)
        self.tool_time += dur
        p.last_tool, p.last_args, p.pending = tool, args_len, (tool, dur)
        r = self._call("on_turn_complete", self._pstate(p, dur if self.oracle else None), self._sstate())
        try:
            act, ttl = r
            ttl = float(ttl)
        except Exception:
            raise PolicyError(f"on_turn_complete must return (action, seconds), got {r!r}") from None
        if act not in ACTIONS or ttl != ttl:
            raise PolicyError(f"on_turn_complete returned invalid value {r!r}")
        if act == "protect" and ttl > 0:
            p.pinned_until = self.now + min(ttl, self.max_ttl)
            self._push(p.pinned_until, TTL, p)
        elif act == "evict":
            self.policy_evictions += 1
            self._set_res(p, 0)
            p.pinned_until = -INF
        else:
            p.pinned_until = -INF
        self._push(self.now + dur, TOOL_DONE, p)
        if self.events is not None:
            self.events.append((self.now, p.task_id, p.k, tool, args_len, dur, act, ttl))

    def _try_start(self, p: _Prog, force: bool) -> bool:
        tin, tout, prefix, _, _, _ = p.turns[p.k]
        usable = min(p.res, prefix)
        need = (tin + tout - usable) * self.kv
        free = self.budget - self.used + (p.res - usable) * self.kv
        if need > free:
            now = self.now
            victims = [q for q in self.holders.values()
                       if q is not p and (force or q.pinned_until <= now)]
            if need > free + sum(q.res for q in victims) * self.kv:
                return False
            victims.sort(key=lambda q: (q.last_use, q.idx))
            for q in victims:
                free += q.res * self.kv
                if q.pinned_until > now:
                    self.forced_evictions += 1
                self.evictions += 1
                self._set_res(q, 0)
                if need <= free:
                    break
        self.queue.remove(p)
        self.running.append(p)
        p.state = S_RUNNING
        p.wait += self.now - p.enq
        p.start = self.now
        self.holders.pop(p.idx, None)
        self._set_res(p, tin + tout)
        p.uncached = tin - usable
        p.recomputed = max(0, prefix - usable)
        p.prefill_rem = float(max(p.uncached, 1))
        p.pos = float(usable)
        p.decode_rem = float(max(tout, 1))
        p.in_prefill = True
        self.n_prefill += 1
        self.prefill_tokens += p.uncached
        self.recomputed_tokens += p.recomputed
        if p.k > 0:
            self.turns_after_first += 1
            rec = self.per_tool.setdefault(p.last_tool or "?", [0, 0])
            rec[0] += 1
            if usable > 0:
                self.hits += 1
                rec[1] += 1
        return True

    def _schedule(self) -> None:
        if not self.queue or len(self.running) >= self.max_batch:
            return
        if self.running:
            # 预检：连最小的请求都放不下时，不必去问策略的优先级（队列很长时这一步最贵）
            now, kv = self.now, self.kv
            room = self.budget - self.used + kv * sum(q.res for q in self.holders.values() if q.pinned_until <= now)
            for p in self.queue:
                tin, tout, prefix, _, _, _ = p.turns[p.k]
                own = p.res if p.pinned_until > now else 0      # 自己被钉住的缓存没算进 room
                if (tin + tout - own) * kv <= room:
                    break
            else:
                return
        s = self._sstate()
        keyed = []
        for p in self.queue:
            pr = self._call("priority", self._pstate(p), s)
            if isinstance(pr, bool) or not isinstance(pr, (int, float)) or pr != pr:
                raise PolicyError(f"priority returned non-numeric value {pr!r}")
            keyed.append((pr, p.enq, p.idx, p))
        keyed.sort(key=lambda x: x[:3])
        for _, _, _, p in keyed:
            if len(self.running) >= self.max_batch:
                break
            self._try_start(p, force=False)
        if not self.running and self.queue:
            for _, _, _, p in keyed:
                if p.state == S_QUEUED and self._try_start(p, force=True):
                    break
            else:
                raise SimError("deadlock: nothing can start even after forced eviction")

    # ---- 主循环 -------------------------------------------------------------
    def run(self) -> dict:
        for p in self.progs:
            self._push(p.arrival, ARRIVE, p)
        if self.cal.engine_model == "step":
            return self._run_step()
        if self.cal.engine_model != "fluid":
            raise SimError(f"unknown engine model {self.cal.engine_model!r}")
        heap, running = self.heap, self.running
        ptps = self.cal.prefill_tps
        while heap or running:
            t_ext = heap[0][0] if heap else INF
            best, who, pr, dr = INF, None, 0.0, 0.0
            if running:
                dr = self.dec_rate[min(len(running), self.max_batch)]
                pr = ptps / self.n_prefill if self.n_prefill else 0.0
                for p in running:
                    d = p.prefill_rem / pr if p.in_prefill else p.decode_rem / dr
                    if d < best:
                        best, who = d, p
            t_int = self.now + best
            if self.now > self.time_limit:
                raise PolicyError(f"collapse: simulated time exceeded {self.time_limit:.0f}s with unfinished tasks")
            dt = (t_ext if t_ext <= t_int else t_int) - self.now
            if self.used > self.mem_peak:
                self.mem_peak = self.used
            if dt > 0:
                self.mem_integral += self.used * dt
                for p in running:
                    if p.in_prefill:
                        p.prefill_rem -= dt * pr
                    else:
                        p.decode_rem -= dt * dr
            if t_ext <= t_int:
                self.now = t_ext
                while heap and heap[0][0] <= self.now:
                    _, _, kind, idx = heapq.heappop(heap)
                    p = self.progs[idx]
                    if kind == ARRIVE:
                        self._enqueue(p)
                    elif kind == TOOL_DONE:
                        self._tool_done(p)
                    # TTL 到期：只需要触发一次调度
            else:
                self.now = t_int
                if who.in_prefill:
                    who.in_prefill = False
                    who.prefill_rem = 0.0
                    self.n_prefill -= 1
                    wall = self.now - who.start
                    self.prefill_time += wall
                    if who.uncached > 0:
                        self.recompute_time += wall * who.recomputed / who.uncached
                else:
                    who.decode_rem = 0.0
                    self._turn_complete(who)
            self._schedule()
        if any(p.state != S_DONE for p in self.progs):
            raise SimError("simulation ended with unfinished tasks")
        return self._metrics()

    def _drain(self) -> None:
        heap = self.heap
        while heap and heap[0][0] <= self.now:
            _, _, kind, idx = heapq.heappop(heap)
            p = self.progs[idx]
            if kind == ARRIVE:
                self._enqueue(p)
            elif kind == TOOL_DONE:
                self._tool_done(p)

    def _prefill_done(self, p: _Prog) -> None:
        p.in_prefill = False
        p.prefill_rem = 0.0
        self.n_prefill -= 1
        wall = self.now - p.start
        self.prefill_time += wall
        if p.uncached > 0:
            self.recompute_time += wall * p.recomputed / p.uncached

    def _run_step(self) -> dict:
        cal = self.cal
        heap, running = self.heap, self.running
        B, t0, pa, pb = cal.step_tokens, cal.step_overhead, cal.prefill_a, cal.prefill_b
        d0, d1, d2 = cal.decode_d0, cal.decode_d1, cal.decode_d2
        while heap or running:
            if self.now > self.time_limit:
                raise PolicyError(f"collapse: simulated time exceeded {self.time_limit:.0f}s with unfinished tasks")
            if self.used > self.mem_peak:
                self.mem_peak = self.used
            if not running:
                t = heap[0][0]
                self.mem_integral += self.used * (t - self.now)
                self.now = t
                self._drain()
                self._schedule()
                continue
            dec = [p for p in running if not p.in_prefill]
            step = d0 + d1 * len(dec) + d2 * sum(p.res for p in dec) if dec else 0.0
            if self.n_prefill:
                # 一步：decode 的请求各出 1 个 token，剩下的额度按启动顺序给 prefill
                budget = B - len(dec)
                fin = []
                dt = t0 + step
                for p in running:
                    if not p.in_prefill:
                        continue
                    if budget <= 0:
                        break
                    c = p.prefill_rem if p.prefill_rem <= budget else float(budget)
                    pos = p.pos
                    dt += pa * c + pb * ((pos + c) * (pos + c) - pos * pos)
                    p.pos = pos + c
                    p.prefill_rem -= c
                    budget -= c
                    if p.prefill_rem <= 0:
                        fin.append(p)
                self.mem_integral += self.used * dt
                self.now += dt
                for p in fin:                    # prefill 结束的那一步同时出第一个 token
                    self._prefill_done(p)
                    p.decode_rem -= 1.0
                    if p.decode_rem <= 0:
                        self._turn_complete(p)
                for p in dec:
                    p.decode_rem -= 1.0
                    if p.decode_rem <= 0:
                        self._turn_complete(p)
            else:
                # 没有 prefill：所有请求以同一速度 decode，直接跳到最近的结束或外部事件
                m = min(p.decode_rem for p in dec)
                t_int = self.now + m * step
                t_ext = heap[0][0] if heap else INF
                if t_ext < t_int:
                    k = math.ceil((t_ext - self.now) / step - 1e-9)      # 引擎只在两步之间接新请求
                    if k < 1:
                        k = 1
                    if k > m:
                        k = m
                else:
                    k = m
                dt = k * step
                self.mem_integral += self.used * dt
                self.now += dt
                for p in dec:
                    p.decode_rem -= k
                    if p.decode_rem <= 1e-9:
                        self._turn_complete(p)
            self._drain()
            self._schedule()
        if any(p.state != S_DONE for p in self.progs):
            raise SimError("simulation ended with unfinished tasks")
        return self._metrics()

    def _metrics(self) -> dict:
        jcts = sorted(p.jct for p in self.progs)
        waits = [p.wait for p in self.progs]
        n = len(jcts)
        total_jct = sum(jcts) or 1.0
        makespan = self.now - min(p.arrival for p in self.progs)
        ct = sorted(self.call_times)
        self.task_records = [(p.task_id, p.arrival, p.jct, p.wait) for p in self.progs]
        return {
            "n_tasks": n,
            "jct_mean": sum(jcts) / n,
            "jct_p50": _pct(jcts, 0.5),
            "jct_p95": _pct(jcts, 0.95),
            "jct_p99": _pct(jcts, 0.99),
            "throughput_per_min": 60.0 * n / makespan if makespan > 0 else 0.0,
            "makespan": makespan,
            "cache_hit_rate": self.hits / self.turns_after_first if self.turns_after_first else 1.0,
            "recompute_token_share": self.recomputed_tokens / self.prefill_tokens if self.prefill_tokens else 0.0,
            "wait_mean": sum(waits) / n,
            "wait_max": max(waits),
            "wait_share": sum(waits) / total_jct,
            "recompute_time_share": self.recompute_time / total_jct,
            "tool_time_share": self.tool_time / total_jct,
            "mem_util": self.mem_integral / (self.budget * makespan) if makespan > 0 else 0.0,
            "mem_peak": self.mem_peak / self.budget,
            "evictions": self.evictions,
            "forced_evictions": self.forced_evictions,
            "policy_evictions": self.policy_evictions,
            "per_tool": {t: {"turns": a, "hits": b, "hit_rate": b / a if a else 1.0}
                         for t, (a, b) in sorted(self.per_tool.items())},
            "n_policy_calls": len(ct),
            "policy_call_mean_us": 1e6 * sum(ct) / len(ct) if ct else 0.0,
            "policy_call_p99_us": 1e6 * _pct(ct, 0.99),
        }
