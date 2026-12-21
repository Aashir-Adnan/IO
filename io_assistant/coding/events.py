"""Fold Claude Code `--output-format stream-json` events into a progress view.

Pure. Event shapes observed with Claude Code 2.1.353 (2026-12-21):
system/init, system/task_summary {detail}, system/permission_denied,
system/api_retry, assistant {message.content[tool_use|text]}, user
{tool_result}, result {subtype, is_error, result, num_turns, duration_ms}.
Anything else is ignored.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["JobView", "apply_event"]

_VERB = {"Read": "Reading", "Edit": "Editing", "Write": "Writing", "Glob": "Looking for",
         "Grep": "Searching for", "Bash": "Running"}
_WRITES = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


@dataclass
class JobView:
    cwd: str
    step: str = "Starting"
    model: str = ""
    sandbox: bool | None = None
    files_touched: list[str] = field(default_factory=list)
    tool_calls: int = 0
    denied: int = 0
    last_text: str = ""
    result: str | None = None
    ok: bool | None = None
    num_turns: int | None = None

    def rel(self, path: str) -> str:
        try:
            return str(Path(path).relative_to(self.cwd))
        except ValueError:
            return path


def _short(s: str, n: int = 80) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _tool_step(v: JobView, name: str, inp: dict) -> str:
    verb = _VERB.get(name, f"Using {name}")
    if "file_path" in inp:
        return f"{verb} {v.rel(inp['file_path'])}"
    if name == "Bash":
        return f"{verb} {_short(inp.get('command', ''))}"
    if "pattern" in inp:
        return f"{verb} {_short(inp['pattern'], 40)}"
    return verb


def apply_event(v: JobView, e: dict) -> None:
    if not isinstance(e, dict):
        return
    kind, sub = e.get("type"), e.get("subtype")
    if kind == "system":
        if sub == "init":
            v.model = e.get("model") or v.model
            v.sandbox = e.get("sandbox_enabled")
        elif sub == "task_summary" and e.get("detail"):
            v.step = _short(e["detail"])
        elif sub == "permission_denied":
            v.denied += 1
        elif sub == "api_retry":
            v.step = f"Model server busy — retry {e.get('attempt', '?')}"
        return
    if kind == "assistant":
        content = (e.get("message") or {}).get("content")
        for b in content if isinstance(content, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use":
                name, inp = b.get("name", "?"), b.get("input") or {}
                v.tool_calls += 1
                v.step = _tool_step(v, name, inp)
                if name in _WRITES and inp.get("file_path"):
                    rel = v.rel(inp["file_path"])
                    if rel not in v.files_touched:
                        v.files_touched.append(rel)
            elif b.get("type") == "text" and (b.get("text") or "").strip():
                v.last_text = b["text"].strip()
        return
    if kind == "result":
        v.result = (e.get("result") or "").strip()
        v.ok = (e.get("subtype") == "success") and not e.get("is_error")
        v.num_turns = e.get("num_turns")
