"""Small per-device UI flags (whether the first-run tour was seen, the sidebar's open/rail choice), kept
in a local JSON file next to widgets.json. Not localStorage: pywebview runs in
private mode and discards it between launches. Never synced."""
from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict


class UiPrefs(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)
    tour_seen: bool = False
    wake_enabled: bool = True        # the user's "Hey IO" switch (Settings / the indicator)
    wake_intro_seen: bool = False    # the one-time explanation card
    sidebar: str = ""        # "" (follow the window width) | "open" | "rail" — the user's last choice


def default_path(configured: str = "~/.local/share/io/ui.json") -> Path:
    return Path(os.path.expanduser(configured))


def load(path: Path) -> dict:
    """The saved prefs; defaults when the file is missing or unusable."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        return UiPrefs(**doc).model_dump()
    except Exception:  # missing, corrupt, or from an incompatible version
        return UiPrefs().model_dump()


def save(path: Path, prefs: dict) -> dict:
    path = Path(path)
    doc = UiPrefs(**prefs).model_dump()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc), encoding="utf-8")
    tmp.replace(path)
    return doc
