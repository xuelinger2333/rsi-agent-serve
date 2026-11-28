"""真机标定：测 KV 预算、prefill 速度、不同并发下的 decode 速度，以及 prefill 对 decode 的干扰。

原始测量写到 calibration/raw/<name>.json，由它导出模拟器用的 calibration/<name>.yaml。
"""
from __future__ import annotations

import json
import random
import subprocess
import threading
import time
from pathlib import Path

from rsi.paths import ROOT
from rsi.real.client import Engine, random_tokens


def _par(fns):
    """同时启动若干个无参函数，返回各自的结果（保持顺序）。"""
    out = [None] * len(fns)
    err = []

    def run(i, fn):
        try:
            out[i] = fn()
        except Exception as e:      # noqa: BLE001
            err.append(e)

    th = [threading.Thread(target=run, args=(i, fn)) for i, fn in enumerate(fns)]
    for t in th:
        t.start()
    for t in th:
        t.join()
    if err:
        raise err[0]
    return out


def _rate(stamps: list[float], lo: int, hi: int) -> float:
    """第 lo 到第 hi 个输出 token 之间的平均速度（token/秒）。"""
    hi = min(hi, len(stamps) - 1)
    return (hi - lo) / (stamps[hi] - stamps[lo]) if stamps[hi] > stamps[lo] else 0.0


def gpu_others() -> str:
    try:
        return subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_memory,process_name",
                               "--format=csv,noheader"], capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:
        return "?"


def measure(eng: Engine, quick: bool = False, log=print) -> dict:
    rng = random.Random(time.time_ns())      # 每次都用新 token，避免命中上一次留下的缓存
    tok = lambda n: random_tokens(rng, n)
    raw: dict = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "gpu_apps": gpu_others()}
    m = eng.metrics()
    raw["engine"] = {k: v for k, v in m.items() if k.startswith("cfg_")}
    eng.complete(tok(2000), 16)      # 预热

    log("A 单请求 prefill")
    raw["prefill_single"] = []
    for n in ([1000, 4000] if quick else [500, 1000, 2000, 4000, 8000, 12000, 16000]):
        for _ in range(1 if quick else 2):
            r = eng.complete(tok(n), 1)
            raw["prefill_single"].append({"n": n, "ttft": r["ttft"], "cached": r["cached_tokens"]})
            log(f"   n={n:6d} ttft={r['ttft']:.3f}s  {n / r['ttft']:.0f} tok/s")

    log("A2 已有缓存前缀时的增量 prefill")
    raw["prefill_incr"] = []
    for c, n in ([(4000, 1000)] if quick else [(4000, 1000), (8000, 1000), (8000, 4000), (14000, 1000), (14000, 2000)]):
        base = tok(c)
        eng.complete(base, 1)
        r = eng.complete(base + tok(n), 1)
        raw["prefill_incr"].append({"prefix": c, "n": n, "ttft": r["ttft"], "cached": r["cached_tokens"]})
        log(f"   前缀={c} 新增={n} 命中={r['cached_tokens']} ttft={r['ttft']:.3f}s")

    log("B 单请求 decode 与上下文长度")
    raw["decode_ctx"] = []
    for n in ([1000] if quick else [500, 4000, 8000, 16000]):
        r = eng.complete(tok(n), 120, stamps=True)
        raw["decode_ctx"].append({"ctx": n, "tps": _rate(r["stamps"], 10, 119)})
        log(f"   ctx={n:6d} {raw['decode_ctx'][-1]['tps']:.1f} tok/s")

    log("C decode 与并发数")
    raw["decode_conc"] = []
    for ctx in ([1000] if quick else [1000, 3000]):
        for n in ([1, 4, 16] if quick else [1, 2, 4, 8, 16, 24, 32]):
            if n * (ctx + 200) > 100000:
                continue
            rs = _par([(lambda p=tok(ctx): eng.complete(p, 200, stamps=True)) for _ in range(n)])
            # 只取所有请求都在 decode 的时间段：从最晚的首 token 到最早的结束
            a = max(r["t0"] + r["ttft"] for r in rs)
            b = min(r["t0"] + r["total"] for r in rs)
            cnt = sum(sum(1 for s in r["stamps"] if a < r["t0"] + s <= b) for r in rs)
            tps = cnt / n / (b - a) if b > a else 0.0
            raw["decode_conc"].append({"ctx": ctx, "n": n, "tps_per_req": tps, "window": b - a})
            log(f"   ctx={ctx} n={n:2d} 每请求 {tps:.1f} tok/s  合计 {tps * n:.0f}")

    log("D 并发 prefill")
    raw["prefill_conc"] = []
    for k in ([2] if quick else [2, 4, 8]):
        rs = _par([(lambda p=tok(4000): eng.complete(p, 1)) for _ in range(k)])
        t0 = min(r["t0"] for r in rs)
        ends = sorted(r["t0"] + r["ttft"] - t0 for r in rs)
        raw["prefill_conc"].append({"k": k, "n": 4000, "ends": ends})
        log(f"   k={k} 各请求完成时刻 {[round(e, 2) for e in ends]}  合计 {k * 4000 / ends[-1]:.0f} tok/s")

    log("E prefill 对正在 decode 的请求的干扰")
    raw["interference"] = []
    for nd, npre in ([(4, 4000)] if quick else [(4, 8000), (8, 8000), (8, 2000), (16, 8000)]):
        res: dict = {}

        def late(p=tok(npre), wait=1.5 + nd * 1000 / 4500):     # 等所有 decode 请求都过了 prefill 再注入
            time.sleep(wait)
            return eng.complete(p, 1)

        rs = _par([(lambda p=tok(1000): eng.complete(p, 400, stamps=True)) for _ in range(nd)] + [late])
        pre = rs[-1]
        t_in, t_out = pre["t0"], pre["t0"] + pre["ttft"]
        before = during = 0
        gaps = []
        st = [rs[0]["t0"] + x for x in rs[0]["stamps"]]
        for x, y in zip(st, st[1:]):
            if t_in < y <= t_out + 0.05 and y - x > 0.06:
                gaps.append(round(y - x, 3))
        t_first = max(r["t0"] + r["ttft"] for r in rs[:-1])
        for r in rs[:-1]:
            for s in r["stamps"]:
                t = r["t0"] + s
                if t_first < t <= t_in:
                    before += 1
                elif t_in < t <= t_out:
                    during += 1
        rec = {"decoders": nd, "prefill_tokens": npre, "prefill_ttft": pre["ttft"],
               "dec_tps_before": before / nd / (t_in - t_first), "dec_tps_during": during / nd / (t_out - t_in), "step_gaps": gaps}
        raw["interference"].append(rec)
        log(f"   {nd} 个 decode + {npre} token prefill：prefill 用时 {rec['prefill_ttft']:.2f}s，"
            f"decode 每请求 {rec['dec_tps_before']:.1f} -> {rec['dec_tps_during']:.1f} tok/s，步长 {gaps}")
    raw["gpu_apps_end"] = gpu_others()
    return raw


def fit(raw: dict, name: str, safety: float = 0.97) -> dict:
    """由原始测量拟合 step 模型的参数，返回可直接写成标定 yaml 的字典。"""
    import numpy as np

    B = 2048        # 引擎每步的 token 额度（vLLM 的 max_num_batched_tokens 默认值；干扰测量里的步长与之吻合）
    # decode：一步的耗时 = d0 + d1*请求数 + d2*上下文总长
    rows, ys = [], []
    for r in raw["decode_ctx"]:
        rows.append([1.0, 1.0, r["ctx"] + 60.0]); ys.append(1.0 / r["tps"])
    for r in raw["decode_conc"]:
        rows.append([1.0, r["n"], r["n"] * (r["ctx"] + 100.0)]); ys.append(1.0 / r["tps_per_req"])
    d, *_ = np.linalg.lstsq(np.array(rows), np.array(ys), rcond=None)
    d0, d1, d2 = (float(x) for x in d)
    # prefill：首 token 时间 = 每步开销*步数 + a*n + b*((c+n)^2-c^2) + 一步 decode
    rows, ys = [], []
    samples = [(0, r["n"] - r["cached"], r["cached"], r["ttft"]) for r in raw["prefill_single"]]
    samples += [(0, r["prefix"] + r["n"] - r["cached"], r["cached"], r["ttft"]) for r in raw["prefill_incr"]]
    for _, n, c, t in samples:
        if n < 900:          # 很短的 prefill 里固定开销占比大，不参与拟合
            continue
        rows.append([float(-(-n // B)), float(n), float((c + n) ** 2 - c ** 2)]); ys.append(t)
    w = 1.0 / np.array(ys)                      # 按相对误差拟合
    q, *_ = np.linalg.lstsq(np.array(rows) * w[:, None], np.array(ys) * w, rcond=None)
    t0, pa, pb = (float(x) for x in q)
    pred = np.array(rows) @ q
    err = float(np.max(np.abs(pred - np.array(ys)) / np.array(ys)))
    blocks, bs = int(raw["engine"]["cfg_num_gpu_blocks"]), int(raw["engine"]["cfg_block_size"])
    kv = 57344
    dec = lambda n, ctx: 1.0 / (d0 + d1 * n + d2 * n * ctx)
    return {
        "name": name, "placeholder": False,
        "gpu": raw.get("gpu", ""), "model": raw.get("model_name", ""), "measured": raw["started"],
        "kv_bytes_per_token": kv,
        "kv_tokens_engine": blocks * bs,
        # 留 3% 余量：引擎按 16 token 一块分配，前缀缓存只能整块复用
        "kv_budget_bytes": int(blocks * bs * safety) * kv,
        "engine_model": "step", "step_tokens": B,
        "step_overhead": round(t0, 6), "prefill_a": pa, "prefill_b": pb,
        "decode_d0": d0, "decode_d1": d1, "decode_d2": d2,
        "prefill_fit_max_rel_err": round(err, 4),
        # 下面两项只给 fluid 模型和提示词用：单请求 4000 token 的 prefill 速度、上下文 6000 时的 decode 速度
        "prefill_tps": round(4000 / (t0 * 2 + pa * 4000 + pb * 4000 ** 2)),
        "decode_tps": {n: round(dec(n, 6000), 1) for n in (1, 2, 4, 8, 16, 32)},
        "max_batch": 32,
    }


def main(name: str, quick: bool = False) -> None:
    import yaml

    eng = Engine()
    raw = measure(eng, quick=quick)
    try:
        raw["gpu"] = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                                    capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:
        raw["gpu"] = "?"
    import os
    raw["model_name"] = os.path.basename(os.environ.get("RSI_MODEL_PATH", "").rstrip("/"))
    out = ROOT / "calibration"
    (out / "raw").mkdir(parents=True, exist_ok=True)
    (out / "raw" / f"{name}.json").write_text(json.dumps(raw, indent=1, ensure_ascii=False), encoding="utf-8")
    if quick:
        print("quick 模式只检查流程，不写标定文件")
        return
    cal = fit(raw, name)
    head = ("# 真机标定，由 `./run.sh calibrate` 生成；原始测量在 calibration/raw/ 下同名 json。\n"
            "# 引擎模型为 step：见 rsi/sim/calibration.py 的说明。\n")
    (out / f"{name}.yaml").write_text(head + yaml.safe_dump(cal, allow_unicode=True, sort_keys=False), encoding="utf-8")
    print(f"写入 calibration/{name}.yaml")
    print(json.dumps(cal, ensure_ascii=False, indent=1))
