"""Backend-neutral agent messages.

The loop keeps the transcript as plain dicts:
  {"role": "system" | "user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [ToolCall, ...]}
  {"role": "tool", "tool_call_id": str, "name": str, "content": str}
Each backend's `agent_step` converts these to its own wire format.
"""
from __future__ import annotations

from dataclasses import dataclass, field

__all__ = ["ToolCall", "AgentTurn", "StepRecord", "AgentResult"]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass(frozen=True)
class AgentTurn:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)


@dataclass(frozen=True)
class StepRecord:
    name: str
    args: dict
    ok: bool
    summary: str          # first line of the result, for progress / cards


@dataclass
class AgentResult:
    status: str           # done | budget | failed
    answer: str
    steps: list[StepRecord]
    run_id: int | None = None
