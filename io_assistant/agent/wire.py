"""Convert the neutral agent transcript to/from Ollama and Anthropic formats.

Pure functions; the backends add only the transport.
"""
from __future__ import annotations

import json
import re
import uuid

from io_assistant.agent.tools import ToolSpec
from io_assistant.agent.types import AgentTurn, ToolCall

__all__ = ["ollama_tools", "ollama_messages", "parse_ollama",
           "anthropic_tools", "anthropic_messages", "parse_anthropic"]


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


def _decode_args(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            v = json.loads(raw)
            return v if isinstance(v, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


_TAGGED = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)


def _calls_in_text(text: str, tool_names: set[str]) -> list[ToolCall]:
    """Small models sometimes write the call as text instead of a structured
    tool_call. Recover it only when it names a real tool with object args."""
    blobs = _TAGGED.findall(text)
    if not blobs:
        stripped = text.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            blobs = [stripped]
    calls = []
    for b in blobs:
        try:
            v = json.loads(b)
        except json.JSONDecodeError:
            continue
        if not isinstance(v, dict):
            continue
        name = v.get("name")
        args = v.get("arguments", v.get("parameters"))
        if name in tool_names and isinstance(args, dict):
            calls.append(ToolCall(_new_id(), name, args))
    return calls


def parse_ollama(message: dict, tool_names: set[str]) -> AgentTurn:
    text = message.get("content") or ""
    calls = []
    for raw in message.get("tool_calls") or []:
        fn = raw.get("function") or {}
        if not fn.get("name"):
            continue
        calls.append(ToolCall(raw.get("id") or _new_id(), fn["name"],
                              _decode_args(fn.get("arguments"))))
    if not calls and tool_names:
        calls = _calls_in_text(text, tool_names)
        if calls:
            text = ""
    return AgentTurn(text=text, tool_calls=calls)


# --- Anthropic ------------------------------------------------------------

def anthropic_tools(specs: list[ToolSpec]) -> list[dict]:
    return [{"name": s.name, "description": s.description, "input_schema": s.json_schema()}
            for s in specs]


def anthropic_messages(messages: list[dict]) -> tuple[str, list[dict]]:
    system_parts, out = [], []
    for m in messages:
        role = m["role"]
        if role == "system":
            system_parts.append(m["content"])
        elif role == "assistant":
            blocks = []
            if m.get("content"):
                blocks.append({"type": "text", "text": m["content"]})
            for c in m.get("tool_calls") or []:
                blocks.append({"type": "tool_use", "id": c.id, "name": c.name, "input": c.args})
            out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]})
        elif role == "tool":
            block = {"type": "tool_result", "tool_use_id": m["tool_call_id"],
                     "content": m["content"]}
            prev = out[-1] if out else None
            if prev and prev["role"] == "user" and isinstance(prev["content"], list) \
                    and prev["content"] and prev["content"][0].get("type") == "tool_result":
                prev["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
        else:
            out.append({"role": "user", "content": m["content"]})
    return "\n\n".join(system_parts), out


def parse_anthropic(content) -> AgentTurn:
    texts, calls = [], []
    for b in content:
        kind = getattr(b, "type", None)
        if kind == "text":
            texts.append(b.text)
        elif kind == "tool_use":
            calls.append(ToolCall(b.id, b.name, dict(b.input or {})))
    return AgentTurn(text="".join(texts).strip(), tool_calls=calls)
