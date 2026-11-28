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
    d = {k: d[k] for k in ("name", "placeholder", "kv_bytes_per_token", "kv_budget_bytes",
                           "prefill_tps", "decode_tps", "max_batch")}
    d.update(overrides)
    return Calibration(sha=hashlib.sha256(raw).hexdigest()[:12], **d)
