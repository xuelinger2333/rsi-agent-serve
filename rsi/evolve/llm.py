"""所有大模型调用都走这里，输入输出全部落盘（环境变量 RSI_LLM_LOG 指向的 jsonl）。

环境变量：RSI_LLM_BASE_URL、RSI_LLM_API_KEY、RSI_LLM_MODEL。
RSI_LLM_BASE_URL=fake 时不联网，返回从参数化策略族里抽的策略（偶尔故意返回违规代码），
只用来验证流程，结果没有任何意义。

省钱相关：
  RSI_LLM_THINKING        默认 disabled：请求里带 thinking={"type": "disabled"}；回复里一旦出现思考内容或思考 token 就报错中止
  RSI_LLM_BUDGET_CNY      本次运行（一份日志）的花费上限，超过后不再发请求，直接抛 BudgetExceeded
  RSI_LLM_PRICE_IN / _HIT / _OUT   每百万 token 的价格（元）：未命中缓存的输入 / 命中缓存的输入 / 输出
余额不足（402）不重试。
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


class BudgetExceeded(RuntimeError):
    pass


def prices() -> tuple[float, float, float]:
    g = lambda k, d: float(os.environ.get(k) or d)      # noqa: E731
    return g("RSI_LLM_PRICE_IN", 2.0), g("RSI_LLM_PRICE_HIT", 0.04), g("RSI_LLM_PRICE_OUT", 8.0)


def cost_of(usage: dict) -> float:
    """按 usage 估算一次调用的花费（元）。没有命中/未命中明细时全按未命中算。"""
    p_in, p_hit, p_out = prices()
    hit = usage.get("prompt_cache_hit_tokens", 0) or 0
    miss = usage.get("prompt_cache_miss_tokens")
    if miss is None:
        miss = (usage.get("prompt_tokens", 0) or 0) - hit
    return (miss * p_in + hit * p_hit + (usage.get("completion_tokens", 0) or 0) * p_out) / 1e6


_spent = {"path": None, "offset": 0, "cny": 0.0}


def spent_cny() -> float:
    """当前日志里已经花掉的钱；增量读取，多个进程各读各的。"""
    path = os.environ.get("RSI_LLM_LOG")
    if not path or not os.path.exists(path):
        return 0.0
    if _spent["path"] != path:
        _spent.update(path=path, offset=0, cny=0.0)
    with open(path, "rb") as f:
        f.seek(_spent["offset"])
        chunk = f.read()
    end = chunk.rfind(b"\n") + 1
    for line in chunk[:end].splitlines():
        try:
            _spent["cny"] += cost_of(json.loads(line).get("usage") or {})
        except ValueError:
            pass
    _spent["offset"] += end
    return _spent["cny"]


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

        cap = float(os.environ.get("RSI_LLM_BUDGET_CNY") or 0)
        if cap and spent_cny() >= cap:
            _log({**rec, "error": f"BudgetExceeded: spent {spent_cny():.3f} >= cap {cap}", "latency_s": 0.0})
            raise BudgetExceeded(f"本次运行的大模型花费已到上限 {cap} 元")
        thinking = os.environ.get("RSI_LLM_THINKING", "disabled")
        extra = {"thinking": {"type": thinking}} if thinking in ("enabled", "disabled") else None
        client = openai.AsyncOpenAI(base_url=s["base_url"], api_key=s["api_key"], timeout=timeout, max_retries=0)
        last = None
        for attempt in range(retries):
            try:
                resp = await client.chat.completions.create(model=s["model"], messages=messages,
                                                            temperature=temperature, max_tokens=max_tokens,
                                                            extra_body=extra)
                break
            except Exception as e:      # 网络错误、限流等：退避重试；余额不足不重试
                last = e
                if getattr(e, "status_code", None) == 402:
                    break
                await asyncio.sleep(2 ** attempt * 2)
        else:
            last = last or RuntimeError("no attempt made")
        if last is not None and "resp" not in locals():
            _log({**rec, "error": f"{type(last).__name__}: {last}", "latency_s": time.time() - t0})
            raise last
        msg = resp.choices[0].message
        reply = msg.content or ""
        u = resp.usage
        ud = u.model_dump() if hasattr(u, "model_dump") else {}
        usage = {"prompt_tokens": ud.get("prompt_tokens", 0) or 0,
                 "completion_tokens": ud.get("completion_tokens", 0) or 0,
                 "prompt_cache_hit_tokens": ud.get("prompt_cache_hit_tokens", 0) or 0,
                 "prompt_cache_miss_tokens": ud.get("prompt_cache_miss_tokens"),
                 "reasoning_tokens": (ud.get("completion_tokens_details") or {}).get("reasoning_tokens", 0) or 0}
        rec["served_model"] = getattr(resp, "model", None)
        if thinking == "disabled" and (usage["reasoning_tokens"] or getattr(msg, "reasoning_content", None)):
            _log({**rec, "reply": reply, "usage": usage, "error": "ThinkingNotDisabled", "latency_s": round(time.time() - t0, 3)})
            raise BudgetExceeded("要求关闭思考，但回复里有思考内容/思考 token，中止以免多花钱")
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
            for k in ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens", "reasoning_tokens"):
                v = (r.get("usage") or {}).get(k, 0) or 0
                out[k] = out.get(k, 0) + v
                t[k] = t.get(k, 0) + v
            out["cost_cny"] = out.get("cost_cny", 0.0) + cost_of(r.get("usage") or {})
    return out
