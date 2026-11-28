"""本地 vLLM 的最小客户端（只用标准库，线程并发）。

提示词直接用 token 序号列表，输出长度用 min_tokens=max_tokens 强制固定，所以一次调用的输入、输出
token 数与 trace 里记录的完全一致；内容是随机 token，不影响速度。
"""
from __future__ import annotations

import http.client
import json
import os
import random
import re
import time
import urllib.request
from urllib.parse import urlparse


def base_url() -> str:
    return os.environ.get("RSI_VLLM_URL") or f"http://127.0.0.1:{os.environ.get('RSI_VLLM_PORT', '8011')}"


def random_tokens(rng: random.Random, n: int) -> list[int]:
    return [rng.randrange(1000, 100000) for _ in range(n)]


class Engine:
    def __init__(self, url: str | None = None, model: str = "local"):
        self.url = url or base_url()
        u = urlparse(self.url)
        self.host, self.port = u.hostname, u.port or 80
        self.model = model

    def metrics(self) -> dict[str, float]:
        """Prometheus 指标里不带 _created 的 vllm:* 项；标签里的配置项也摊平成键。"""
        text = urllib.request.urlopen(self.url + "/metrics", timeout=10).read().decode()
        out: dict = {}
        for line in text.splitlines():
            if not line.startswith("vllm:") or "_created" in line or "_bucket" in line:
                continue
            m = re.match(r"vllm:(\w+)(\{.*\})?\s+(\S+)$", line)
            if not m:
                continue
            name, labels, val = m.groups()
            if name == "cache_config_info" and labels:
                for k, v in re.findall(r'(\w+)="([^"]*)"', labels):
                    out[f"cfg_{k}"] = v
            elif labels and "reason=" in labels:
                continue
            else:
                out[name] = float(val)
        return out

    def complete(self, prompt_ids: list[int], out_tokens: int, stamps: bool = False) -> dict:
        """返回 {t0, ttft, total, cached_tokens, prompt_tokens, token_ids, [stamps]}；时间为 perf_counter 秒。"""
        body = json.dumps({
            "model": self.model, "prompt": prompt_ids, "max_tokens": out_tokens, "min_tokens": out_tokens,
            "temperature": 0, "repetition_penalty": 1.0, "ignore_eos": True, "return_token_ids": True,
            "stream": True, "stream_options": {"include_usage": True},
        })
        conn = http.client.HTTPConnection(self.host, self.port, timeout=1800)
        t0 = time.perf_counter()
        conn.request("POST", "/v1/completions", body, {"Content-Type": "application/json"})
        resp = conn.getresponse()
        if resp.status != 200:
            msg = resp.read()[:400].decode(errors="replace")
            conn.close()
            raise RuntimeError(f"vLLM HTTP {resp.status}: {msg}")
        ids: list[int] = []
        ts: list[float] = []
        ttft = None
        usage = {}
        for raw in resp:
            if not raw.startswith(b"data: "):
                continue
            data = raw[6:].strip()
            if data == b"[DONE]":
                break
            now = time.perf_counter()
            j = json.loads(data)
            if j.get("usage"):
                usage = j["usage"]
            for c in j.get("choices") or ():
                got = c.get("token_ids") or ()
                if got:
                    if ttft is None:
                        ttft = now - t0
                    ids.extend(got)
                    if stamps:
                        ts.extend([now - t0] * len(got))
        total = time.perf_counter() - t0
        conn.close()
        det = usage.get("prompt_tokens_details") or {}
        out = {"t0": t0, "ttft": ttft if ttft is not None else total, "total": total,
               "cached_tokens": int(det.get("cached_tokens") or 0),
               "prompt_tokens": int(usage.get("prompt_tokens") or len(prompt_ids)), "token_ids": ids}
        if stamps:
            out["stamps"] = ts
        return out
