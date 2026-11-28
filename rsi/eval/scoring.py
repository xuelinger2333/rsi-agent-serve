"""评分函数。

分数 = 平均任务完成时间的负值，先对到达种子取平均，再跨到达率取平均。
无效条件（任一成立则 valid=False）：
  * 加载器的静态约束不通过、策略抛异常或返回值不合法
  * 单次调用太慢：均值或 p99 超过 1 毫秒
  * 改了 stats 以外的状态（模块全局或实例属性在运行前后不一致）
  * 饿死：最长排队等待（各次模拟取平均）超过 max(参考策略的 2 倍, 60 秒)
  * 尾部：p99 完成时间（各次模拟取平均）比参考策略（Continuum）差 20% 以上
  * 崩溃：模拟时间超过参考策略总时长的 COLLAPSE_FACTOR 倍仍有任务没完成（提前终止，省评估时间）

规则版本 SCORING_VERSION = 2。版本 1 对每一次模拟单独卡 p99 和 "最长等待 > 20 * max(平均等待, 1 秒)"：
240 个任务的 p99 只是倒数第三个任务，噪声很大；低负载下平均等待接近 0，任何 20 秒以上的等待都算饿死，
连参考策略自己换一组到达种子都会被判无效。版本 2 改成跨模拟取平均、并且相对参考策略来判。
没有参考策略时（评估参考策略本身）不做这两项检查。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from rsi.policies.loader import LoadedPolicy
from rsi.sim.calibration import Calibration
from rsi.sim.engine import PolicyError, Simulator
from rsi.traces.io import make_workload

CALL_LIMIT_US = 1000.0
SCORING_VERSION = 2
STARVE_FACTOR = 2.0
STARVE_FLOOR_S = 60.0
P99_SLACK = 1.2
COLLAPSE_FACTOR = 5.0
DIAG_KEYS = ("jct_mean", "jct_p95", "jct_p99", "throughput_per_min", "cache_hit_rate",
             "recompute_token_share", "wait_mean", "wait_max", "wait_share", "recompute_time_share",
             "tool_time_share", "mem_util", "mem_peak", "evictions", "forced_evictions", "policy_call_mean_us")


@dataclass
class EvalSpec:
    tasks: list
    calib: Calibration
    rates: list
    seeds: list
    stats_enabled: bool = False
    oracle: bool = False
    n_tasks: int | None = None
    tool_scale: tuple = ()
    rate_schedule: tuple | None = None
    _workloads: dict = field(default_factory=dict, repr=False)

    def workload(self, rate, seed):
        key = (rate, seed)
        if key not in self._workloads:
            self._workloads[key] = make_workload(self.tasks, rate, seed, self.n_tasks, self.rate_schedule)
        return self._workloads[key]


def run_one(lp: LoadedPolicy, spec: EvalSpec, rate, seed, time_limit=float("inf")) -> tuple[dict | None, list[str]]:
    inst = lp.new()
    before = lp.state_snapshot(inst)
    sim = Simulator(spec.workload(rate, seed), spec.calib, inst, stats_enabled=spec.stats_enabled,
                    oracle=spec.oracle, tool_scale=spec.tool_scale, time_limit=time_limit)
    try:
        m = sim.run()
    except PolicyError as e:
        return None, [f"policy_error: {e}"]
    reasons = []
    if lp.state_snapshot(inst) != before:
        reasons.append("mutated_state_outside_stats")
    if m["policy_call_mean_us"] > CALL_LIMIT_US or m["policy_call_p99_us"] > CALL_LIMIT_US:
        reasons.append(f"too_slow: mean {m['policy_call_mean_us']:.0f}us p99 {m['policy_call_p99_us']:.0f}us")
    return m, reasons


def evaluate(lp: LoadedPolicy, spec: EvalSpec, ref: dict | None = None) -> dict:
    """ref: 参考策略的 evaluate() 结果，用于 p99 约束和相对值。"""
    per_rate, reasons, runs = {}, [], {}
    for rate in spec.rates:
        ms = []
        for seed in spec.seeds:
            limit = COLLAPSE_FACTOR * ref["runs"][f"{rate}|{seed}"]["makespan"] if ref is not None else float("inf")
            m, rs = run_one(lp, spec, rate, seed, limit)
            if m is None:
                return {"valid": False, "score": None, "reasons": rs, "per_rate": {}, "runs": {}}
            reasons += [f"rate={rate} seed={seed}: {r}" for r in rs]
            runs[f"{rate}|{seed}"] = m
            ms.append(m)
        agg = {k: sum(m[k] for m in ms) / len(ms) for k in DIAG_KEYS}
        tools: dict = {}
        for m in ms:
            for t, d in m["per_tool"].items():
                a = tools.setdefault(t, {"turns": 0, "hits": 0})
                a["turns"] += d["turns"]
                a["hits"] += d["hits"]
        agg["per_tool_hit_rate"] = {t: round(d["hits"] / d["turns"], 4) if d["turns"] else 1.0
                                    for t, d in tools.items()}
        per_rate[str(rate)] = agg
    jct = sum(a["jct_mean"] for a in per_rate.values()) / len(per_rate)
    if ref is not None:
        avg = lambda d, k: sum(m[k] for m in d.values()) / len(d)       # noqa: E731
        p99, rp99 = avg(runs, "jct_p99"), avg(ref["runs"], "jct_p99")
        if p99 > P99_SLACK * rp99:
            reasons.append(f"tail: mean p99 {p99:.0f}s vs ref {rp99:.0f}s")
        wmax, rwmax = avg(runs, "wait_max"), avg(ref["runs"], "wait_max")
        if wmax > max(STARVE_FACTOR * rwmax, STARVE_FLOOR_S):
            reasons.append(f"starvation: mean max wait {wmax:.0f}s vs ref {rwmax:.0f}s")
    out = {"valid": not reasons, "score": -jct, "jct_mean": jct, "reasons": reasons,
           "per_rate": per_rate, "runs": runs}
    if ref is not None:
        out["vs_ref_pct"] = 100.0 * (jct - ref["jct_mean"]) / ref["jct_mean"]
    return out
