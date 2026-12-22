"""IO configuration from the UI (Account panel → IO configuration).

Only the options in EDITABLE can be changed, each type- and choice-checked in
Python. Changes are merged into the gitignored config.local.toml beside
config.toml (load_config deep-merges it), never into the shipped file. The
database URL, service host / remote token, OAuth client secrets and update
repo are deliberately absent: they are not UI-editable. Changes apply on the
next launch."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from io_assistant.config import Config


class SettingsError(ValueError):
    pass


@dataclass(frozen=True)
class Field:
    key: str                     # "section.name"
    label: str
    kind: str                    # "bool" | "choice" | "text"
    group: str
    help: str = ""
    choices: tuple[str, ...] = field(default=())


EDITABLE: tuple[Field, ...] = (
    Field("ui.name", "Your name", "text", "You", "Used in greetings. Empty = your OS user name."),
    Field("ui.fullscreen", "Open fullscreen", "bool", "You"),
    Field("backend.provider", "Model", "choice", "Intelligence",
          "local = everything on this machine. anthropic / hybrid send requests to api.anthropic.com.",
          ("local", "anthropic", "hybrid")),
    Field("backend.profile", "Local profile", "choice", "Intelligence",
          "quality uses a bigger model and can make the machine sluggish.", ("light", "quality")),
    Field("backend.embedder", "Memory search", "choice", "Intelligence",
          "builtin runs on the CPU and keeps the chat model loaded.", ("auto", "ollama", "builtin")),
    Field("agent.enabled", "Computer access", "bool", "Computer",
          "Let IO look through your folders to answer."),
    Field("agent.writes", "Allow file changes", "bool", "Computer",
          "IO still asks before changing anything in a folder, and every change can be undone."),
    Field("files.enabled", "File library", "bool", "Computer"),
    Field("web.enabled", "Web answers", "bool", "Online",
          "Searches through your own SearXNG; result pages are fetched directly."),
    Field("sync.enabled", "Memory sync", "bool", "Online", "Sync memory to your own Google Drive."),
    Field("updates.enabled", "Check for updates", "bool", "Online"),
    Field("voice.stt_provider", "Speech to text", "choice", "Voice",
          "soniox streams audio to Soniox and needs SONIOX_API_KEY.",
          ("whisper", "whisper-stream", "soniox")),
)
BY_KEY = {f.key: f for f in EDITABLE}


def _get(config: Config, key: str):
    section, name = key.split(".", 1)
    return getattr(getattr(config, section), name)


def current_values(config: Config, pending: dict | None = None) -> dict:
    vals = {f.key: _get(config, f.key) for f in EDITABLE}
    vals.update(pending or {})
    return vals


def _check(key: str, value):
    f = BY_KEY.get(key)
    if f is None:
        raise SettingsError(f"{key} can't be changed here")
    if f.kind == "bool" and not isinstance(value, bool):
        raise SettingsError(f"{key} must be true or false")
    if f.kind == "choice" and value not in f.choices:
        raise SettingsError(f"{key} must be one of {', '.join(f.choices)}")
    if f.kind == "text" and (not isinstance(value, str) or len(value) > 200 or "\n" in value):
        raise SettingsError(f"{key} must be a short line of text")


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        s = v.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{s}"'
    raise SettingsError(f"can't store {type(v).__name__} in config.local.toml")


def _dump(data: dict) -> str:
    """config.local.toml is flat tables of scalars (top-level scalars first)."""
    out = [f"{k} = {_toml_value(v)}" for k, v in data.items() if not isinstance(v, dict)]
    for sec, tbl in data.items():
        if isinstance(tbl, dict):
            out += ["", f"[{sec}]"] + [f"{k} = {_toml_value(v)}" for k, v in tbl.items()]
    return "# Your own overrides of config.toml (IO's Account panel writes here).\n" + \
        "\n".join(out).lstrip("\n") + "\n"


def read_local(path: Path) -> dict:
    return tomllib.loads(path.read_text()) if path.exists() else {}


def pending_values(path: Path) -> dict:
    """Editable values set in config.local.toml (what the next launch uses)."""
    data, out = read_local(path), {}
    for f in EDITABLE:
        sec, name = f.key.split(".", 1)
        if name in data.get(sec, {}):
            out[f.key] = data[sec][name]
    return out


def apply_changes(path: Path, changes: dict) -> dict:
    for k, v in changes.items():
        _check(k, v)
    return write_values(path, {tuple(k.split(".", 1)): v for k, v in changes.items()})


def write_values(path: Path, values: dict, drop: list | None = None) -> dict:
    """Merge already-validated {(section, name): value} into config.local.toml,
    first removing any (section, name) in `drop` (keys that no longer exist)."""
    data = read_local(path)
    for sec, name in drop or []:
        data.get(sec, {}).pop(name, None)
    for (sec, name), v in values.items():
        data.setdefault(sec, {})[name] = v
    text = _dump(data)
    tomllib.loads(text)                      # never write a file we can't read back
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(text)
    tmp.replace(path)
    return data
