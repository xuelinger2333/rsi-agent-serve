"""模拟器的标定参数：每台 GPU、每个模型一份 yaml。"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass
class Calibration:
    name: str
    placeholder: bool
    kv_bytes_per_token: int
    kv_budget_bytes: int
    prefill_tps: float
    decode_tps: dict            # 并发数 -> 每个请求的 token/秒
    max_batch: int
    sha: str = ""
    # engine_model="fluid"：prefill 与 decode 互不影响（最初的假设，占位标定用）。
    # engine_model="step"：按真机引擎的一步一步来算。每一步最多处理 step_tokens 个 token：正在 decode 的请求各
    #   出 1 个 token，剩下的额度按先来后到给 prefill。一步的耗时 =
    #     step_overhead + decode 部分 (decode_d0 + decode_d1*请求数 + decode_d2*这些请求的上下文总长)
    #                   + prefill 部分 (prefill_a*n + prefill_b*((c+n)^2 - c^2))，c 为该请求已算好的位置
    engine_model: str = "fluid"
    step_tokens: int = 2048
    step_overhead: float = 0.0
    prefill_a: float = 0.0
    prefill_b: float = 0.0
    decode_d0: float = 0.0
    decode_d1: float = 0.0
    decode_d2: float = 0.0

    def decode_table(self) -> list[float]:
        """下标为并发数 n（1..max_batch）的每请求 decode 速度，线性插值。"""
        pts = sorted((int(k), float(v)) for k, v in self.decode_tps.items())
        out = [0.0]
        for n in range(1, self.max_batch + 1):
            if n <= pts[0][0]:
                out.append(pts[0][1])
            elif n >= pts[-1][0]:
                out.append(pts[-1][1])
            else:
                for (a, va), (b, vb) in zip(pts, pts[1:]):
                    if a <= n <= b:
                        out.append(va + (vb - va) * (n - a) / (b - a))
                        break
        return out


def load_calibration(path: str | Path, **overrides) -> Calibration:
    raw = Path(path).read_bytes()
    d = yaml.safe_load(raw)
    keys = ("name", "placeholder", "kv_bytes_per_token", "kv_budget_bytes", "prefill_tps", "decode_tps",
            "max_batch", "engine_model", "step_tokens", "step_overhead", "prefill_a", "prefill_b",
            "decode_d0", "decode_d1", "decode_d2")
    d = {k: d[k] for k in keys if k in d}
    d.update(overrides)
    return Calibration(sha=hashlib.sha256(raw).hexdigest()[:12], **d)
