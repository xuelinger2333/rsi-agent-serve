"""状况检查：模拟器和约束检查的基本性质。"""
import pytest

from rsi.baselines.build import baseline, fit_continuum
from rsi.eval.scoring import EvalSpec, evaluate
from rsi.policies.loader import PolicyViolation, load_source, render_with_params, static_check
from rsi.paths import BASELINE_DIR, ROOT
from rsi.sim.calibration import load_calibration
from rsi.traces.synth import generate

CAL = ROOT / "calibration" / "placeholder_3090_7b.yaml"
TASKS = generate("unit", 40, 0)
OK_SRC = (BASELINE_DIR / "vllm_default.py").read_text(encoding="utf-8")


def _spec(rate=0.1, **over):
    return EvalSpec(TASKS, load_calibration(CAL, **over), [rate], [0])


def test_deterministic():
    a = evaluate(baseline("continuum", fit_continuum(TASKS)), _spec())
    b = evaluate(baseline("continuum", fit_continuum(TASKS)), _spec())
    assert a["jct_mean"] == b["jct_mean"]


def test_unlimited_memory_all_policies_tie():
    spec = _spec(kv_budget_bytes=10**15, max_batch=10**4, decode_tps={1: 50, 10000: 50})
    jcts = [evaluate(baseline(n), spec)["jct_mean"] for n in ("vllm_default", "fixed_ttl", "continuum", "autellix")]
    assert max(jcts) - min(jcts) < 1e-6 * max(jcts)
    assert evaluate(baseline("vllm_default"), spec)["per_rate"]["0.1"]["cache_hit_rate"] == 1.0


def test_jct_lower_bound():
    """完成时间不可能小于工具耗时加上最快速度下的 decode 时间。"""
    spec = _spec(rate=0.01)
    r = evaluate(baseline("vllm_default"), spec)
    floor = sum(sum(t["tool_time"] + t["out_tokens"] / 55 for t in task["turns"]) for task in TASKS) / len(TASKS)
    assert r["jct_mean"] >= floor


def test_static_violations():
    assert static_check(OK_SRC) == []
    assert any("banned_import" in r for r in static_check("import os\n" + OK_SRC))
    assert any("banned_name" in r for r in static_check(OK_SRC + "\nx = open('f')\n"))
    assert any("too_long" in r for r in static_check(OK_SRC + "\n" * 300))
    assert any("missing_method" in r for r in static_check("class Policy:\n    pass\n"))
    with pytest.raises(PolicyViolation):
        load_source("import socket\n" + OK_SRC)


def test_state_outside_stats_is_caught():
    src = OK_SRC.replace('return "none"', 'CACHE.append(1)\n        return "none"') + "\nCACHE = []\n"
    r = evaluate(load_source(src), _spec())
    assert not r["valid"] and any("mutated_state" in x for x in r["reasons"])


def test_bad_return_and_exception_are_invalid():
    bad = OK_SRC.replace('return ("release", 0.0)', 'return ("keep", 0.0)')
    assert not evaluate(load_source(bad), _spec())["valid"]
    boom = OK_SRC.replace("return p.enqueue_time", "return 1 // 0")
    assert not evaluate(load_source(boom), _spec())["valid"]


def test_stats_only_persist_when_enabled():
    src = OK_SRC.replace('return "none"', 's.stats["n"] = s.stats.get("n", 0) + 1\n        return "none"')
    src = src.replace("return p.enqueue_time", 'return -p.enqueue_time if s.stats.get("n") else p.enqueue_time')
    off = evaluate(load_source(src), _spec(rate=0.3))
    spec_on = _spec(rate=0.3)
    spec_on.stats_enabled = True
    on = evaluate(load_source(src), spec_on)
    assert off["jct_mean"] == evaluate(baseline("vllm_default"), _spec(rate=0.3))["jct_mean"]
    assert on["jct_mean"] != off["jct_mean"]


def test_render_with_params_roundtrip():
    src = (BASELINE_DIR / "continuum.py").read_text(encoding="utf-8")
    out = render_with_params(src, {"default_ttl": 1.25, "ttl_by_tool": {"bash": 3.0}})
    lp = load_source(out)
    assert lp.module_ns["PARAMS"]["default_ttl"] == 1.25 and lp.module_ns["PARAMS"]["ttl_by_tool"] == {"bash": 3.0}


# ---- step 引擎模型：用手算的小例子核对 ------------------------------------------
def _step_cal(**over):
    from rsi.sim.calibration import Calibration

    d = dict(name="toy", placeholder=True, kv_bytes_per_token=1, kv_budget_bytes=10**9, prefill_tps=100.0,
             decode_tps={1: 10}, max_batch=32, engine_model="step", step_tokens=100, step_overhead=0.0,
             prefill_a=0.01, prefill_b=0.0, decode_d0=0.1, decode_d1=0.0, decode_d2=0.0)
    d.update(over)
    return Calibration(**d)


def _one_turn(tid, tin, tout):
    return {"task_id": tid, "repo": "r", "kind": "coding",
            "turns": [{"in_tokens": tin, "out_tokens": tout, "prefix_len": 0, "tool": None,
                       "tool_args_len": 0, "tool_time": 0.0}]}


def _sim(workload, cal):
    from rsi.sim.engine import Simulator

    s = Simulator(workload, cal, baseline("vllm_default").new())
    s.run()
    return {tid: jct for tid, _, jct, _ in s.task_records}


def test_step_single_request():
    # prefill 250 个 token 分三步（100、100、50）共 2.5 秒，最后一步同时出第 1 个 token；其余 4 个 token 各 0.1 秒
    assert _sim([(0.0, _one_turn("a", 250, 5))], _step_cal())["a"] == pytest.approx(2.9)


def test_step_prefill_blocks_decode():
    # a 在 0.1 秒开始 decode，本应在 10.0 秒结束。b 在 1.0 秒到达，prefill 200 个 token：
    # 三步分别处理 99、99、2 个 token，每步 = 0.1（a 出 1 个 token）+ prefill 时间，共 1.09+1.09+0.12=2.3 秒。
    # 这 2.3 秒里 a 只出了 3 个 token，所以 a 推迟到 12.0 秒结束。
    r = _sim([(0.0, _one_turn("a", 10, 100)), (1.0, _one_turn("b", 200, 1))], _step_cal())
    assert r["b"] == pytest.approx(2.3)
    assert r["a"] == pytest.approx(12.0)


def test_step_prefill_is_first_come_first_served():
    # 两个请求同时到达，各 prefill 300 个 token：先启动的 3 秒完成，后启动的 6 秒完成（不是各占一半）
    r = _sim([(0.0, _one_turn("a", 300, 1)), (0.0, _one_turn("b", 300, 1))], _step_cal())
    assert sorted(r.values()) == pytest.approx([3.0, 6.0])


def test_step_context_slows_prefill():
    # prefill_b 让位置越靠后的 token 越慢：100 个 token 一步，耗时 = 0.01*100 + 1e-4*100^2 = 2 秒
    assert _sim([(0.0, _one_turn("a", 100, 1))], _step_cal(prefill_b=1e-4))["a"] == pytest.approx(2.0)


def test_apply_patch():
    import pytest
    from rsi.evolve.search import apply_patch
    src = "class Policy:\n    A = 1\n    B = 2\n    def f(self):\n        return self.A\n"
    r = "CHANGE: x\n<<<<<<< SEARCH\n    A = 1\n=======\n    A = 3\n    C = 4\n>>>>>>> REPLACE\n"
    assert apply_patch(src, r) == src.replace("    A = 1\n", "    A = 3\n    C = 4\n")
    # 行尾空白不同也能对上；删除一行
    r = "<<<<<<< SEARCH\n    B = 2  \n=======\n>>>>>>> REPLACE"
    assert apply_patch(src, r) == src.replace("    B = 2\n", "\n")
    # 两个块依次应用
    r = "<<<<<<< SEARCH\n    A = 1\n=======\n    A = 5\n>>>>>>> REPLACE\n<<<<<<< SEARCH\n    B = 2\n=======\n    B = 6\n>>>>>>> REPLACE"
    assert "A = 5" in apply_patch(src, r) and "B = 6" in apply_patch(src, r)
    for bad in ("<<<<<<< SEARCH\n    Z = 9\n=======\n    Z = 1\n>>>>>>> REPLACE",       # 找不到
                "<<<<<<< SEARCH\n    \n=======\nx\n>>>>>>> REPLACE", "no blocks here"):
        with pytest.raises(ValueError):
            apply_patch(src, bad)
    with pytest.raises(ValueError):         # 不唯一
        apply_patch("x = 1\ny = 1\nx = 1\n", "<<<<<<< SEARCH\nx = 1\n=======\nx = 2\n>>>>>>> REPLACE")
    full = "```python\nclass Policy:\n    pass\n```"
    assert apply_patch(src, full) == "class Policy:\n    pass\n"


def test_clamp_method():
    from rsi.exp.rsi_loop import clamp_method, parse_meta
    base = {"start": "fitted", "guidance": "", "temperature": 0.8, "parallel": 4, "history_len": 8,
            "max_change_lines": 10, "patience": 16}
    m = clamp_method({"start": "weird", "guidance": "g" * 3000, "temperature": 9, "parallel": "2", "patience": 1,
                      "unknown": 1}, base, 40)
    assert m["start"] == "fitted" and len(m["guidance"]) == 1500 and m["temperature"] == 1.2
    assert m["parallel"] == 2 and m["patience"] == 8 and "unknown" not in m and m["history_len"] == 8
    assert parse_meta('text {"diagnosis": "d", "method": {"start": "tuned"}} tail')["method"]["start"] == "tuned"
