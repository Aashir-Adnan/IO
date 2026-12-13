"""Agent tool specs — what the model is offered, and argument validation.

The model proposes a call (name + args); `validate_args` checks it against the
spec in Python before anything runs. Specs render to the JSON-schema shape both
Ollama and Anthropic tool calling accept.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

__all__ = [
    "Param", "ToolSpec", "ToolError", "ToolArgError",
    "READ_TOOLS", "TOOLS_BY_NAME", "validate_args",
]


class ToolError(Exception):
    """A tool refused or failed; the message goes back to the model verbatim."""


class ToolArgError(ToolError):
    """The model's arguments don't match the tool's spec."""


@dataclass(frozen=True)
class Param:
    type: Literal["string", "integer"]
    description: str
    required: bool = True


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    kind: Literal["read", "write", "shell"]
    params: dict[str, Param] = field(default_factory=dict)

    def json_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {k: {"type": p.type, "description": p.description}
                           for k, p in self.params.items()},
            "required": [k for k, p in self.params.items() if p.required],
        }


READ_TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "list_dir", "List a folder's contents (folders end in '/', files show size).",
        "read", {
            "path": Param("string", "folder path; '~' is the user's home"),
            "depth": Param("integer", "levels to show, 1-3 (default 1)", required=False),
        }),
    ToolSpec(
        "glob", "Find files by NAME pattern under a folder, e.g. '**/*.pdf' "
                "('**/' = any depth). Matches names only; it does NOT look inside "
                "files — use grep for that.",
        "read", {
            "pattern": Param("string", "glob pattern relative to root"),
            "root": Param("string", "folder to search under"),
        }),
    ToolSpec(
        "grep", "Search INSIDE files under a folder for a word or regular expression. "
                "Use this to find which files mention a name, word or topic. "
                "Returns path:line: text for each match. Use (?i) for case-insensitive.",
        "read", {
            "pattern": Param("string", "Python regular expression"),
            "root": Param("string", "folder to search under"),
            "glob": Param("string", "only files matching this pattern, e.g. '*.pdf'; omit "
                                    "to search every file",
                          required=False),
        }),
    ToolSpec(
        "read_file", "Read a file's text with line numbers (pdf and docx too). "
                     "Long files come in pages: pass offset to continue.",
        "read", {
            "path": Param("string", "file path"),
            "offset": Param("integer", "first line to read, from 1", required=False),
            "limit": Param("integer", "how many lines", required=False),
        }),
    ToolSpec(
        "stat", "Show whether a path is a file or folder, its size and modified time.",
        "read", {"path": Param("string", "file or folder path")}),
)

TOOLS_BY_NAME: dict[str, ToolSpec] = {s.name: s for s in READ_TOOLS}


def validate_args(spec: ToolSpec, args: dict | None) -> dict:
    if not isinstance(args, dict):
        raise ToolArgError(f"{spec.name}: arguments must be an object")
    out: dict = {}
    for name, p in spec.params.items():
        if name not in args or args[name] is None or args[name] == "":
            if p.required:
                raise ToolArgError(f"{spec.name}: missing required argument '{name}'")
            continue
        v = args[name]
        if p.type == "integer":
            try:
                v = int(v)
            except (TypeError, ValueError):
                raise ToolArgError(f"{spec.name}: '{name}' must be an integer") from None
        else:
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                v = str(v)
            if not isinstance(v, str):
                raise ToolArgError(f"{spec.name}: '{name}' must be a string")
        out[name] = v
    return out
