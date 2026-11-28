"""策略接口。

被进化的对象是一个只依赖标准库的 Python 文件，里面定义 `class Policy`，带下面三个方法。
策略文件不需要 import 本模块（鸭子类型），这样同一份文件可以被模拟器和真机引擎加载。

三个钩子里各字段的含义：

on_turn_complete(p, s) -> (action, ttl_seconds)   一次模型调用结束、工具开始时
    p.turn_index        已完成的模型调用次数（>=1）
    p.context_tokens    本次调用结束后的上下文长度
    p.kv_bytes          该上下文 KV cache 占用的显存
    p.last_tool         刚触发的工具名；p.last_tool_args_len 为其参数长度
    p.tool_history      此前已结束的工具 (工具名, 实际耗时)，不含刚触发的这个
    动作： "protect" 钉住缓存 ttl 秒，期间不会被别人挤掉；到期后变为可被挤掉
           "release" / "none" 缓存留在显存里，但别人需要显存时可以挤掉（LRU）
           "evict"   立刻丢弃

on_turn_arrival(p, s) -> action                   工具返回、下一次调用进入队列时
    p.tool_history      已包含刚结束的工具及其实际耗时
    p.kv_bytes          缓存此刻实际占用的显存，0 表示已被丢弃
    动作： "protect" 排队期间钉住缓存   "release" 排队期间可被挤掉
           "evict"   丢弃               "none"    保持现状（原有的 ttl 继续计时）

priority(p, s) -> number                          排队优先级，越小越先运行；相同则先入队者先运行
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Action = Literal["protect", "release", "evict", "none"]
ACTIONS = ("protect", "release", "evict", "none")


@dataclass(frozen=True, slots=True)
class ProgramState:
    program_id: str
    arrival_time: float          # 任务首次到达
    turn_index: int              # 已完成的模型调用次数
    context_tokens: int          # 当前上下文长度
    kv_bytes: int                # KV cache 实际占用的显存
    last_tool: str | None        # 刚触发（或刚返回）的工具名
    last_tool_args_len: int      # 工具参数长度
    tool_history: tuple          # ((工具名, 实际耗时), ...)
    attained_service: float      # 该任务已用掉的 GPU 服务时间（秒）
    enqueue_time: float          # 当前这次调用进入队列的时刻
    oracle_tool_time: float | None = None   # 只有理想策略能看到：刚触发工具的真实耗时


@dataclass(frozen=True, slots=True)
class SystemState:
    now: float
    gpu_free_bytes: int
    gpu_total_bytes: int
    queue_len: int
    num_running: int
    stats: dict                  # 策略自己维护的统计量；阶段 A 每次调用都是空字典，阶段 B 起跨调用保留


class Policy:
    """接口说明用的基类；策略文件不必继承它。"""

    def on_turn_complete(self, p: ProgramState, s: SystemState) -> tuple[Action, float]:
        return ("release", 0.0)

    def on_turn_arrival(self, p: ProgramState, s: SystemState) -> Action:
        return "none"

    def priority(self, p: ProgramState, s: SystemState) -> float:
        return p.enqueue_time
