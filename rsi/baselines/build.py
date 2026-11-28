"""基线策略的构造：Continuum 的离线拟合、调参、理想策略的网格、随机策略抽样。"""
from __future__ import annotations

import itertools
import random

from rsi.eval.scoring import EvalSpec, evaluate
from rsi.paths import BASELINE_DIR
from rsi.policies.loader import LoadedPolicy, load_policy
from rsi.traces.io import tool_stats

PENALTY = 1e9


def baseline(name: str, params: dict | None = None) -> LoadedPolicy:
    return load_policy(BASELINE_DIR / f"{name}.py", params=params)


def fit_continuum(evolve_tasks: list[dict], quantile: float = 0.9, scale: float = 1.0,
                  default_ttl: float = 5.0, max_ttl: float = 60.0, protect_on_arrival: bool = True) -> dict:
    """离线画像：每类工具取耗时的某个分位数作存活时间。只能用 evolve 集来拟合。"""
    table = {}
    for tool, st in tool_stats(evolve_tasks).items():
        xs_q = _quantile_from(evolve_tasks, tool, quantile)
        table[tool] = round(xs_q * scale, 3)
    return {"ttl_by_tool": table, "default_ttl": default_ttl, "max_ttl": max_ttl,
            "protect_on_arrival": protect_on_arrival}


def _quantile_from(tasks, tool, q):
    xs = sorted(turn["tool_time"] for t in tasks for turn in t["turns"] if turn.get("tool") == tool)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def tune_continuum(evolve_tasks: list[dict], spec: EvalSpec, ref: dict, n_trials: int, seed: int):
    """对 Continuum 的参数做贝叶斯优化（TPE）。返回 (最优参数, 最优评估结果, 每次试验的记录)。"""
    import optuna

    optuna.logging.set_verbosity(optuna.logging.WARNING)
    history = []

    def params_of(trial):
        return fit_continuum(
            evolve_tasks,
            quantile=trial.suggest_float("quantile", 0.3, 0.99),
            scale=trial.suggest_float("scale", 0.3, 3.0, log=True),
            default_ttl=trial.suggest_float("default_ttl", 0.0, 30.0),
            max_ttl=trial.suggest_float("max_ttl", 2.0, 300.0, log=True),
            protect_on_arrival=trial.suggest_categorical("protect_on_arrival", [True, False]))

    def objective(trial):
        params = params_of(trial)
        r = evaluate(baseline("continuum", params), spec, ref)
        history.append({"eval": len(history) + 1, "valid": r["valid"], "jct_mean": r.get("jct_mean"),
                        "params": dict(trial.params)})
        trial.set_user_attr("params", params)
        return r["jct_mean"] if r["valid"] else PENALTY

    study = optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(seed=seed))
    study.optimize(objective, n_trials=n_trials)
    best = study.best_trial.user_attrs["params"]
    if not any(h["valid"] for h in history):        # 一个有效的都没有：退回离线拟合的参数，而不是挑一个无效的
        best = fit_continuum(evolve_tasks)
    return best, evaluate(baseline("continuum", best), spec, ref), history


def tune_oracle(spec: EvalSpec, ref: dict):
    """理想策略只有很少几个旋钮，直接网格搜索。spec.oracle 必须为 True。"""
    best = None
    for hold, prio, poa in itertools.product([1, 2, 5, 10, 20, 40, 80, 1e9], ["prog_fcfs", "las"], [True, False]):
        params = {"max_hold": hold, "prio_mode": prio, "protect_on_arrival": poa}
        r = evaluate(baseline("oracle", params), spec)
        if best is None or r["jct_mean"] < best[1]["jct_mean"]:
            best = (params, r)
    return best


def sample_parametric(rng: random.Random, tools: list[str]) -> dict:
    """从参数化策略族里随机抽一个合法策略。"""
    return {
        "ttl_by_tool": {t: (0.0 if rng.random() < 0.2 else round(10 ** rng.uniform(-1, 2.1), 3)) for t in tools},
        "default_ttl": round(10 ** rng.uniform(-1, 1.5), 3),
        "long_args_len": rng.choice([0, 20, 40, 80, 160]),
        "long_args_scale": round(10 ** rng.uniform(-1, 1.3), 3),
        "max_protect_tokens": rng.choice([0, 0, 4000, 8000, 12000]),
        "arrival_action": rng.choice(["protect", "protect", "none", "release"]),
        "prio_mode": rng.choice(["req_fcfs", "prog_fcfs", "las", "short_context"]),
        "quantum": rng.choice([2.0, 5.0, 10.0, 30.0]),
    }
