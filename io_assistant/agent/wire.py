"""Convert the neutral agent transcript to/from Ollama's format.

Pure functions; the backend adds only the transport.
"""
from __future__ import annotations

import json
import uuid

from io_assistant.agent.repair import recover_calls, repair_json, resolve_name
from io_assistant.agent.tools import ToolSpec
from io_assistant.agent.types import AgentTurn, ToolCall

__all__ = ["ollama_tools", "ollama_messages", "parse_ollama"]


def _new_id() -> str:
    return "call_" + uuid.uuid4().hex[:12]


# --- Ollama ---------------------------------------------------------------

def ollama_tools(specs: list[ToolSpec]) -> list[dict]:
    return [{"type": "function", "function": {
        "name": s.name, "description": s.description, "parameters": s.json_schema()}}
        for s in specs]


def ollama_messages(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        role = m["role"]
        if role == "assistant":
            msg = {"role": "assistant", "content": m.get("content") or ""}
            calls = m.get("tool_calls") or []
            if calls:
                msg["tool_calls"] = [{"function": {"name": c.name, "arguments": c.args}}
                                     for c in calls]
            out.append(msg)
        elif role == "tool":
            out.append({"role": "tool", "content": m["content"], "tool_name": m["name"]})
        else:
            out.append({"role": role, "content": m["content"]})
    return out


def _strict_args(raw) -> dict | None:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            v = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return v if isinstance(v, dict) else None
    return None


def parse_ollama(message: dict, tool_names: set[str], *, repair: bool = True) -> AgentTurn:
    """Ollama chat message -> AgentTurn.

    Clean native `tool_calls` (an offered tool name, object arguments) are used
    as they are. Otherwise, with `repair`, the deterministic fallback in
    agent/repair.py fixes damaged arguments and recovers calls the model wrote
    into the content. Recovered calls are proposals like any other: the loop
    still validates them (tools.validate_args) and FsTools checks the
    AccessGate. Content that holds no recognisable call stays the text reply.
    `repair=False` is the strict baseline the tool-call benchmark compares to.
    """
    text = message.get("content") or ""
    native = []                                  # (id, name, strict args | None, raw args)
    for raw in message.get("tool_calls") or []:
        fn = raw.get("function") or {}
        if fn.get("name"):
            native.append((raw.get("id") or _new_id(), fn["name"],
                           _strict_args(fn.get("arguments")), fn.get("arguments")))
    clean = bool(native) and all(a is not None and (not tool_names or n in tool_names)
                                 for _, n, a, _ in native)
    if clean or not repair:
        calls = [ToolCall(i, n, a if a is not None else {}) for i, n, a, _ in native]
        return AgentTurn(text=text, tool_calls=calls)
    if not tool_names:
        return AgentTurn(text=text, tool_calls=[ToolCall(i, n, a or {}) for i, n, a, _ in native])

    fixed = []                                   # damaged native calls, repaired in place
    for i, n, a, raw in native:
        name = resolve_name(n, tool_names)
        args = a if a is not None else _repair_args(raw)
        fixed.append((i, name, args))
    if fixed and all(name and args is not None for _, name, args in fixed):
        return AgentTurn(text=text, tool_calls=[ToolCall(i, n, a) for i, n, a in fixed],
                         repaired=True)
    recovered = recover_calls(text, tool_names)
    if recovered:
        return AgentTurn(text="", tool_calls=[ToolCall(_new_id(), n, a) for n, a in recovered],
                         repaired=True)
    # Nothing recoverable: hand the native calls on as they are, so validation
    # reports the problem back to the model instead of the turn vanishing.
    return AgentTurn(text=text, tool_calls=[ToolCall(i, n, a if a is not None else {})
                                            for i, n, a, _ in native])


def _repair_args(raw) -> dict | None:
    v = repair_json(raw) if isinstance(raw, str) else None
    return v if isinstance(v, dict) else None
