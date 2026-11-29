"""实验运行器：所有结果只能经由这里写入，保证目录和文件格式固定。

results/<实验ID>/runs/<时间>_<机器>_<提交号>_s<种子>/
    manifest.json   这次运行是什么：提交号、机器、种子、trace 与标定的哈希、状态
    config.yaml     实际生效的完整配置
    metrics.json    全部指标；其中 headline 是进 INDEX.md 的那一行
    summary.md      人读的一页结论
    其余文件由各实验自己决定（curve.csv、best_policy.py、archive/ ...）

冒烟运行（--smoke）写到 results/_scratch/，不进 git。
"""
from __future__ import annotations

import json
import os
import platform
import re
import socket
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

import yaml

from rsi.paths import EXPERIMENTS_DIR, RESULTS_DIR, ROOT, resolve
from rsi.sim.calibration import load_calibration
from rsi.eval.scoring import SCORING_VERSION
from rsi.traces.io import file_sha, load_traces

EXPERIMENTS: dict = {}


def experiment(exp_id: str):
    def deco(fn):
        EXPERIMENTS[exp_id] = fn
        return fn
    return deco


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:
        return ""


def machine_name() -> str:
    name = os.environ.get("RSI_MACHINE") or socket.gethostname()
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "unknown"


def load_config(exp_id: str, smoke: bool, overrides: dict | None = None) -> dict:
    cfg = yaml.safe_load((EXPERIMENTS_DIR / "_common.yaml").read_text(encoding="utf-8")) or {}
    cfg.update(yaml.safe_load((EXPERIMENTS_DIR / f"{exp_id}.yaml").read_text(encoding="utf-8")) or {})
    over = cfg.pop("smoke", None) or {}
    if smoke:
        cfg.update(over)
    cfg.update(overrides or {})
    return cfg


class RunContext:
    def __init__(self, exp_id: str, seed: int, smoke: bool, unseal: bool = False, overrides: dict | None = None,
                 resume: str | None = None):
        self.exp_id, self.seed, self.smoke, self.unseal = exp_id, seed, smoke, unseal
        self.cfg = load_config(exp_id, smoke, overrides)
        sha = _git("rev-parse", "--short=7", "HEAD") or "nogit"
        dirty = bool(_git("status", "--porcelain", "--untracked-files=no", "--", ".", ":!results"))
        self.run_id = f"{datetime.now():%Y%m%d-%H%M%S}_{machine_name()}_{sha}{'-dirty' if dirty else ''}_s{seed}"
        base = RESULTS_DIR / "_scratch" if smoke else RESULTS_DIR
        self.resumed = bool(resume)
        if resume:      # 续跑：沿用原目录、原配置和原种子，已完成的部分由实验自己从日志里恢复
            self.run_id = resume
            self.dir = base / exp_id / "runs" / resume
            old = json.loads((self.dir / "manifest.json").read_text(encoding="utf-8"))
            self.seed = seed = old["seed"]
            overrides = old.get("overrides") or {}
            self.cfg = yaml.safe_load((self.dir / "config.yaml").read_text(encoding="utf-8"))
        else:
            self.dir = base / exp_id / "runs" / self.run_id
            self.dir.mkdir(parents=True, exist_ok=False)
        self.calib = load_calibration(resolve(self.cfg["calibration"]))
        self._traces: dict = {}
        self._t0 = time.time()
        self.metrics: dict = {}
        self.manifest = {
            "exp_id": exp_id, "run_id": self.run_id, "title": self.cfg.get("title", ""),
            "status": "running", "started": datetime.now().isoformat(timespec="seconds"),
            "seed": seed, "smoke": smoke, "overrides": overrides or {}, "git_sha": sha, "git_dirty": dirty, "machine": machine_name(),
            "scoring_version": SCORING_VERSION, "platform": platform.platform(), "python": sys.version.split()[0],
            "command": " ".join(sys.argv[1:]),
            "calibration": {"file": self.cfg["calibration"], "name": self.calib.name,
                            "sha": self.calib.sha, "placeholder": self.calib.placeholder},
            "traces": {},
        }
        if resume:
            self.manifest.update(run_id=resume, started=old["started"], git_sha=old["git_sha"], git_dirty=old["git_dirty"],
                                 command=old.get("command", ""), traces=old.get("traces", {}),
                                 resumed=(old.get("resumed") or []) + [{
                                     "at": datetime.now().isoformat(timespec="seconds"), "git_sha": sha, "git_dirty": dirty,
                                     "previous_status": old.get("status"), "previous_error": old.get("error")}])
        else:
            self.save_text("config.yaml", yaml.safe_dump(self.cfg, allow_unicode=True, sort_keys=False))
        self._write_manifest()

    def traces(self, split: str) -> list[dict]:
        if split == "test" and not self.unseal:
            raise PermissionError("test 集是封存的：只有 T_final_test 加 --unseal 才能读取")
        if split not in self._traces:
            path = resolve(self.cfg["traces"][split])
            self._traces[split] = load_traces(path)
            self.manifest["traces"][split] = {"file": self.cfg["traces"][split], "sha": file_sha(path),
                                              "n_tasks": len(self._traces[split])}
            self._write_manifest()
        return self._traces[split]

    def log(self, msg: str) -> None:
        line = f"[{time.time() - self._t0:7.1f}s] {msg}"
        print(line, flush=True)
        with open(self.dir / "run.txt", "a", encoding="utf-8", newline="\n") as f:
            f.write(line + "\n")

    def save_json(self, name: str, obj) -> None:
        self.save_text(name, json.dumps(obj, ensure_ascii=False, indent=1))

    def save_text(self, name: str, text: str) -> None:
        p = self.dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")

    def _write_manifest(self) -> None:
        self.save_json("manifest.json", self.manifest)

    def finish(self, status: str, error: str | None = None) -> None:
        self.manifest.update(status=status, finished=datetime.now().isoformat(timespec="seconds"),
                             duration_s=round(time.time() - self._t0, 1))
        if error:
            self.manifest["error"] = error
        self._write_manifest()
        self.save_json("metrics.json", self.metrics)


def run_experiment(exp_id: str, seed: int = 0, smoke: bool = False, unseal: bool = False,
                   overrides: dict | None = None, resume: str | None = None) -> Path:
    import rsi.exp.experiments  # noqa: F401  注册所有实验
    import rsi.exp.rsi_loop  # noqa: F401

    if exp_id not in EXPERIMENTS:
        raise SystemExit(f"未知实验 {exp_id}；可选：{', '.join(sorted(EXPERIMENTS))}")
    ctx = RunContext(exp_id, seed, smoke, unseal, overrides, resume)
    ctx.log(f"{'resume' if resume else 'run'} {ctx.run_id} -> {ctx.dir.relative_to(ROOT)}")
    try:
        EXPERIMENTS[exp_id](ctx)
        ctx.finish(getattr(ctx, "status", None) or "ok")
    except BaseException as e:
        ctx.log(traceback.format_exc())
        ctx.finish("failed", f"{type(e).__name__}: {e}")
        raise
    ctx.log("done")
    if not smoke:
        from rsi.exp.report import write_index
        write_index()
    return ctx.dir
