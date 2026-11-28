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
