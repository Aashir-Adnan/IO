"""Backend-neutral agent messages.

The loop keeps the transcript as plain dicts:
  {"role": "system" | "user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [ToolCall, ...]}
  {"role": "tool", "tool_call_id": str, "name": str, "content": str}
Each backend's `agent_step` converts these to its own wire format.
"""
from __future__ import annotations

from dataclasses import dataclass, field

__all__ = ["ToolCall", "AgentTurn", "StepRecord", "PendingApproval", "AgentResult", "Outcome"]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass(frozen=True)
class AgentTurn:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    repaired: bool = False    # calls came from agent/repair.py, not clean tool_calls


@dataclass(frozen=True)
class StepRecord:
    name: str
    args: dict
    ok: bool
    summary: str          # first line of the result, for progress / cards
    diff: str = ""        # short unified diff when the step changed a file's text


@dataclass(frozen=True)
class PendingApproval:
    """What a paused run is waiting on. `kind` "grant": allow changes under
    `folder` for the rest of this run. `kind` "access": the call reaches a path
    outside the allowed places; allow IO to work in `folder` (this task, or
    always)."""
    kind: str
    folder: str
    call: ToolCall
    detail: str           # one line for the user: the first action under the grant


@dataclass
class AgentResult:
    status: str           # done | budget | failed | paused
    answer: str
    steps: list[StepRecord]
    run_id: int | None = None
    pending: PendingApproval | None = None   # set when status == "paused"
    grants: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Outcome:
    """One executed (or declined) call with its full result; the loop keeps them
    in `AgentLoop.outcomes` so a deterministic caller can phrase the answer
    itself, without a model call."""
    call: ToolCall
    ok: bool
    text: str
    undo: dict | None = None
    hard: bool = False        # a hard stop (IO never works there)
    declined: bool = False    # the user said no to an access / grant ask
