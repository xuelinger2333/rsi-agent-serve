"""命令行入口：python -m rsi <命令>（或 ./run.sh <命令>）。"""
from __future__ import annotations

import argparse
import json
import sys

from rsi.paths import ROOT, load_env, resolve


def cmd_traces(a) -> None:
    from rsi.traces.io import save_traces, tool_stats
    from rsi.traces.synth import generate_all

    for name, tasks in generate_all(a.seed).items():
        path = ROOT / "traces" / "synthetic" / f"{name}.jsonl"
        save_traces(path, tasks)
        turns = sum(len(t["turns"]) for t in tasks)
        print(f"{path.relative_to(ROOT)}: {len(tasks)} tasks, {turns} turns, tools={list(tool_stats(tasks))}")


def cmd_sim(a) -> None:
    from rsi.eval.scoring import EvalSpec, evaluate
    from rsi.policies.loader import load_policy
    from rsi.sim.calibration import load_calibration
    from rsi.traces.io import load_traces

    spec = EvalSpec(load_traces(resolve(a.traces)), load_calibration(resolve(a.calibration)),
                    a.rates, list(range(a.seeds)), stats_enabled=a.stats)
    r = evaluate(load_policy(resolve(a.policy)), spec)
    r.pop("runs")
    print(json.dumps(r, ensure_ascii=False, indent=1))


def cmd_check(a) -> None:
    from rsi.policies.loader import PolicyViolation, load_policy

    try:
        lp = load_policy(resolve(a.policy))
        print(f"OK  {a.policy}  sha={lp.sha}  lines={len(lp.source.splitlines())}")
    except PolicyViolation as e:
        print("VIOLATION:", *e.reasons, sep="\n  ")
        sys.exit(1)


def cmd_exp(a) -> None:
    from rsi.exp.runner import run_experiment

    import yaml

    over = {}
    for item in a.set or []:
        k, v = item.split("=", 1)
        over[k] = yaml.safe_load(v)
    run_experiment(a.id, seed=a.seed, smoke=a.smoke, unseal=a.unseal, overrides=over, resume=a.resume)


def cmd_calibrate(a) -> None:
    from rsi.real.calibrate import main as cal_main

    cal_main(a.name, quick=a.quick)


def cmd_report(a) -> None:
    from rsi.exp.report import write_index

    print(write_index())


def main(argv=None) -> None:
    if not sys.flags.utf8_mode and argv is None:
        # 中文 Windows 的默认编码是 GBK，第三方库按默认编码读写文件会出错；统一用 UTF-8 模式重启自己
        import os
        import subprocess

        sys.exit(subprocess.call([sys.executable, "-X", "utf8", "-m", "rsi", *sys.argv[1:]],
                                 env={**os.environ, "PYTHONUTF8": "1"}))
    load_env()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="rsi")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("traces", help="生成合成 trace")
    p.add_argument("--seed", type=int, default=0)
    p.set_defaults(fn=cmd_traces)
    p = sub.add_parser("sim", help="用一个策略文件跑模拟器")
    p.add_argument("policy")
    p.add_argument("--traces", default="traces/synthetic/evolve.jsonl")
    p.add_argument("--calibration", default="calibration/placeholder_3090_7b.yaml")
    p.add_argument("--rates", type=float, nargs="+", default=[0.08])
    p.add_argument("--seeds", type=int, default=1)
    p.add_argument("--stats", action="store_true", help="让 stats 跨调用保留（阶段 B）")
    p.set_defaults(fn=cmd_sim)
    p = sub.add_parser("check", help="检查策略文件是否满足硬约束")
    p.add_argument("policy")
    p.set_defaults(fn=cmd_check)
    p = sub.add_parser("exp", help="运行一个登记过的实验")
    p.add_argument("id")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--smoke", action="store_true", help="小规模试跑，结果写到 results/_scratch/")
    p.add_argument("--resume", metavar="RUN_ID", help="续跑/重新汇总一个已有的运行（沿用原目录和配置）")
    p.add_argument("--unseal", action="store_true", help="允许读取 test 集（仅 T_final_test）")
    p.add_argument("--set", action="append", metavar="KEY=VALUE", help="覆盖实验配置里的一项，会记进 manifest")
    p.set_defaults(fn=cmd_exp)
    p = sub.add_parser("calibrate", help="真机标定（需要本地 vLLM 已启动：scripts/serve_vllm.sh start）")
    p.add_argument("--name", required=True, help="标定名，例如 cs528_3090_qwen25_7b")
    p.add_argument("--quick", action="store_true", help="只跑少量测量检查流程，不写标定文件")
    p.set_defaults(fn=cmd_calibrate)
    p = sub.add_parser("report", help="重新生成 results/INDEX.md")
    p.set_defaults(fn=cmd_report)
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
