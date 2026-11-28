"""所有大模型调用都走这里，输入输出全部落盘（环境变量 RSI_LLM_LOG 指向的 jsonl）。

环境变量：RSI_LLM_BASE_URL、RSI_LLM_API_KEY、RSI_LLM_MODEL。
RSI_LLM_BASE_URL=fake 时不联网，返回从参数化策略族里抽的策略（偶尔故意返回违规代码），
只用来验证流程，结果没有任何意义。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import re
import time

from openevolve.llm.base import LLMInterface

FAKE_TOOLS = ["bash", "edit", "grep", "install", "read_file", "run_tests"]


def settings() -> dict:
    return {"base_url": os.environ.get("RSI_LLM_BASE_URL", ""), "api_key": os.environ.get("RSI_LLM_API_KEY", ""),
            "model": os.environ.get("RSI_LLM_MODEL", "deepseek-chat")}


def is_fake() -> bool:
    return settings()["base_url"] == "fake"


def available() -> bool:
    s = settings()
    return is_fake() or bool(s["api_key"] and s["base_url"])


def _log(rec: dict) -> None:
    path = os.environ.get("RSI_LLM_LOG")
    if path:
        # 多个线程/进程同时追加：一次系统调用写完整行，避免行被撕开
        data = (json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8")
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0))
        try:
            os.write(fd, data)
        finally:
            os.close(fd)


def _fake_reply(messages: list[dict]) -> str:
    from rsi.baselines.build import sample_parametric
    from rsi.paths import BASELINE_DIR
    from rsi.policies.loader import render_with_params

    seed = hashlib.sha256((messages[-1]["content"] + str(time.time_ns())).encode()).hexdigest()
    rng = random.Random(seed)
    src = render_with_params((BASELINE_DIR / "parametric.py").read_text(encoding="utf-8"),
                             sample_parametric(rng, FAKE_TOOLS))
    if rng.random() < 0.15:
        src = "import os\n" + src
    return "Here is a new policy.\n\n```python\n" + src + "```\n"


def extract_code(reply: str) -> str:
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", reply, re.S)
    return (max(blocks, key=len) if blocks else reply).strip() + "\n"


async def achat(messages: list[dict], *, temperature: float = 0.7, max_tokens: int = 4096,
                tag: str = "", retries: int = 3, timeout: float = 180.0) -> str:
    s = settings()
    t0 = time.time()
    rec = {"ts": t0, "tag": tag, "model": s["model"], "temperature": temperature, "messages": messages}
    if is_fake():
        reply, usage = _fake_reply(messages), {"prompt_tokens": 0, "completion_tokens": 0}
    else:
        import openai

        client = openai.AsyncOpenAI(base_url=s["base_url"], api_key=s["api_key"], timeout=timeout)
        last = None
        for attempt in range(retries):
            try:
                resp = await client.chat.completions.create(model=s["model"], messages=messages,
                                                            temperature=temperature, max_tokens=max_tokens)
                break
            except Exception as e:      # 网络错误、限流等：退避重试
                last = e
                await asyncio.sleep(2 ** attempt * 2)
        else:
            _log({**rec, "error": f"{type(last).__name__}: {last}", "latency_s": time.time() - t0})
            raise last
        reply = resp.choices[0].message.content or ""
        u = resp.usage
        usage = {"prompt_tokens": getattr(u, "prompt_tokens", 0) or 0,
                 "completion_tokens": getattr(u, "completion_tokens", 0) or 0}
    _log({**rec, "reply": reply, "usage": usage, "latency_s": round(time.time() - t0, 3)})
    return reply


def chat(messages: list[dict], **kw) -> str:
    return asyncio.run(achat(messages, **kw))


class LoggedLLM(LLMInterface):
    """给 OpenEvolve 用的客户端。"""

    def __init__(self, model_cfg=None):
        self.temperature = getattr(model_cfg, "temperature", None) or 0.7
        self.max_tokens = getattr(model_cfg, "max_tokens", None) or 4096

    async def generate(self, prompt: str, **kwargs) -> str:
        return await self.generate_with_context("", [{"role": "user", "content": prompt}], **kwargs)

    async def generate_with_context(self, system_message: str, messages: list[dict], **kwargs) -> str:
        msgs = ([{"role": "system", "content": system_message}] if system_message else []) + list(messages)
        return await achat(msgs, temperature=kwargs.get("temperature", self.temperature),
                           max_tokens=kwargs.get("max_tokens", self.max_tokens), tag="evolve")


def init_client(model_cfg):
    return LoggedLLM(model_cfg)


def usage_summary(log_path) -> dict:
    """从落盘的日志里汇总调用次数和 token 数。"""
    out = {"calls": 0, "errors": 0, "corrupt_lines": 0, "prompt_tokens": 0, "completion_tokens": 0, "by_tag": {}}
    if not os.path.exists(log_path):
        return out
    with open(log_path, encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                out["corrupt_lines"] += 1
                continue
            out["calls"] += 1
            out["errors"] += "error" in r
            t = out["by_tag"].setdefault(r.get("tag", ""), {"calls": 0, "errors": 0, "prompt_tokens": 0, "completion_tokens": 0})
            t["calls"] += 1
            t["errors"] += "error" in r
            for k in ("prompt_tokens", "completion_tokens"):
                v = (r.get("usage") or {}).get(k, 0)
                out[k] += v
                t[k] += v
    return out
