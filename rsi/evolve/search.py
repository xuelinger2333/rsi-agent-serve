"""各种搜索方案，统一返回 {"best_source", "best", "n_evals"}；逐次评估记录都在 evals.jsonl 里。"""
from __future__ import annotations

import os
import random
import shutil
import tarfile
from pathlib import Path

from rsi.baselines.build import sample_parametric
from rsi.evolve import llm
from rsi.evolve.evaluator import score_source
from rsi.paths import BASELINE_DIR
from rsi.policies.loader import render_with_params

EVALUATOR_FILE = Path(__file__).with_name("evaluator.py")


def _pick(cands: list[tuple[str, dict]]) -> dict:
    valid = [(s, r) for s, r in cands if r["valid"]]
    if not valid:
        return {"best_source": None, "best": None, "n_evals": len(cands)}
    s, r = min(valid, key=lambda x: x[1]["jct_mean"])
    return {"best_source": s, "best": r, "n_evals": len(cands)}


def random_search(tools: list[str], budget: int, seed: int) -> dict:
    """同预算随机搜索：从参数化策略族里抽 budget 个。"""
    rng = random.Random(f"random-search-{seed}")
    base = (BASELINE_DIR / "parametric.py").read_text(encoding="utf-8")
    cands = []
    for i in range(budget):
        src = render_with_params(base, sample_parametric(rng, tools))
        cands.append((src, score_source(src, arm="random_search", extra={"i": i})))
    return _pick(cands)


def user_prompt(ref_source: str, ref_feedback: str) -> str:
    return ("Here is the reference policy and its evaluation feedback. Write a better policy.\n\n"
            f"```python\n{ref_source}```\n\nFeedback for the reference policy:\n{ref_feedback}\n")


def llm_samples(system: str, ref_source: str, ref_feedback: str, n: int, arm: str, temperature: float) -> dict:
    """大模型独立写 n 版、不迭代：n=1 是一次性生成，n=预算 是 best-of-N。"""
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user_prompt(ref_source, ref_feedback)}]
    cands = []
    for i in range(n):
        try:
            src = llm.extract_code(llm.chat(msgs, temperature=temperature, tag=arm))
        except Exception as e:
            cands.append(("", {"valid": False, "jct_mean": None, "reasons": [f"llm_error: {e}"]}))
            continue
        cands.append((src, score_source(src, arm=arm, extra={"i": i})))
    return _pick(cands)


def openevolve_search(system: str, initial_source: str, iterations: int, seed: int, work_dir: Path,
                      temperature: float = 0.7, parallel: int = 4, islands: int = 3) -> dict:
    """OpenEvolve：整文件重写，MAP-Elites + 岛模型。"""
    from openevolve.api import run_evolution
    from openevolve.config import Config, LLMModelConfig

    work_dir.mkdir(parents=True, exist_ok=True)
    init = work_dir / "initial_program.py"
    init.write_text(initial_source, encoding="utf-8", newline="\n")
    s = llm.settings()
    cfg = Config()
    cfg.max_iterations = iterations
    cfg.checkpoint_interval = max(iterations, 1)
    cfg.random_seed = seed
    cfg.language = "python"
    cfg.diff_based_evolution = False
    cfg.log_level = "WARNING"
    cfg.log_dir = str(work_dir / "logs")
    cfg.llm.api_base = s["base_url"] or "http://unused"
    cfg.llm.api_key = s["api_key"] or "unused"
    cfg.llm.temperature = temperature
    cfg.llm.models = [LLMModelConfig(name=s["model"], api_base=cfg.llm.api_base, api_key=cfg.llm.api_key,
                                     init_client=llm.init_client, weight=1.0, temperature=temperature,
                                     max_tokens=4096, timeout=180, retries=3, retry_delay=5, random_seed=seed)]
    cfg.prompt.system_message = system
    cfg.prompt.include_artifacts = True
    cfg.prompt.suggest_simplification_after_chars = 12000  # 默认 500 字符就催促精简，会误导
    cfg.database.random_seed = seed
    cfg.database.num_islands = islands
    cfg.database.population_size = 200
    cfg.database.log_prompts = False          # 提示词和回复已经由 rsi.evolve.llm 落盘
    cfg.evaluator.cascade_evaluation = False
    cfg.evaluator.parallel_evaluations = parallel
    cfg.evaluator.timeout = 300
    out = work_dir / "openevolve"
    result = run_evolution(initial_program=str(init), evaluator=str(EVALUATOR_FILE), config=cfg,
                           iterations=iterations, output_dir=str(out), cleanup=False)
    best_src = result.best_code
    res = {"best_source": best_src, "best": score_source(best_src, arm="evolve_final") if best_src else None,
           "n_evals": iterations + 1}
    with tarfile.open(work_dir / "openevolve.tar.gz", "w:gz") as tar:      # 谱系和检查点，阶段 D 回放用
        tar.add(out, arcname="openevolve")
    shutil.rmtree(out, ignore_errors=True)
    shutil.rmtree(work_dir / "logs", ignore_errors=True)
    return res
