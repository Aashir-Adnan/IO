"""Per-planet visual themes for the galaxy map.

A theme is presentation, not life memory: it lives in a small local JSON file
(like widgets.json), stores only overrides, and never syncs. Every value a
model proposes passes through `clamp_patch` (whitelisted presets, coerced
colours, clamped numbers) before `apply_patch` merges it — see
docs/superpowers/specs/2026-12-13-galaxy-map-design.md §3–4.
"""
from __future__ import annotations

import colorsys
import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

__all__ = ["PRESETS", "Theme", "ThemeStore", "apply_patch", "clamp_patch",
           "coerce_color", "default_theme", "hex_to_hls", "hls_to_hex", "NAMED_COLORS"]

PRESETS = ("rocky", "gas", "ice", "desert", "ocean", "lava", "crystal", "verdant")
Preset = Literal["rocky", "gas", "ice", "desert", "ocean", "lava", "crystal", "verdant"]
HEX = r"^#[0-9a-f]{6}$"
TILT = (-60.0, 60.0)
WIDTH = (0.1, 1.0)
MAX_THEMES = 300
_PLANET_ID = re.compile(r"^[a-z0-9_]+(:[a-z0-9_\-]+)?$")

# A deliberately small, opinionated colour vocabulary: what people say out loud.
NAMED_COLORS = {
    "red": "#e5383b", "dark red": "#8b1a1a", "crimson": "#c1121f", "maroon": "#6a040f",
    "orange": "#ff8a2a", "amber": "#ffb000", "gold": "#e8b931", "golden": "#e8b931",
    "yellow": "#ffd93d", "lime": "#a3e635", "green": "#2fbf71", "dark green": "#1b5e3a",
    "emerald": "#10b981", "mint": "#98f5c8", "teal": "#14b8a6", "turquoise": "#2dd4bf",
    "cyan": "#22d3ee", "sky": "#7cc6ff", "sky blue": "#7cc6ff", "light blue": "#8fc1ff",
    "blue": "#3b6cff", "dark blue": "#1a2a8a", "navy": "#14215e", "cobalt": "#2346c8",
    "indigo": "#4b3bd6", "violet": "#8b5cf6", "purple": "#9b4dff", "lavender": "#c4b5fd",
    "magenta": "#e040fb", "pink": "#ff6fb5", "hot pink": "#ff2e93", "rose": "#f43f5e",
    "coral": "#ff7f6b", "peach": "#ffb48a", "brown": "#8a5a3b", "tan": "#c9a27a",
    "sand": "#dcc08e", "beige": "#e6d5b8", "white": "#f4f4ff", "silver": "#c0c6d6",
    "grey": "#8a8f9c", "gray": "#8a8f9c", "black": "#121218", "ice": "#bfe9ff",
}


def coerce_color(v) -> str | None:
    """'#abc' / '#AABBCC' / 'rgb(1,2,3)' / a colour name → '#rrggbb', else None."""
    if not isinstance(v, str):
        return None
    s = v.strip().lower()
    if s in NAMED_COLORS:
        return NAMED_COLORS[s]
    if re.fullmatch(r"#[0-9a-f]{3}", s):
        return "#" + "".join(c * 2 for c in s[1:])
    if re.fullmatch(r"#[0-9a-f]{6}", s):
        return s
    m = re.fullmatch(r"rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)", s)
    if m:
        rgb = [min(255, int(x)) for x in m.groups()]
        return "#" + "".join(f"{c:02x}" for c in rgb)
    return None


def hex_to_hls(h: str) -> tuple[float, float, float]:
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hls(r, g, b)


def hls_to_hex(h: float, l: float, s: float) -> str:
    r, g, b = colorsys.hls_to_rgb(h % 1.0, min(1, max(0, l)), min(1, max(0, s)))
    return "#" + "".join(f"{round(c * 255):02x}" for c in (r, g, b))


class Palette(BaseModel):
    primary: str = Field(pattern=HEX)
    secondary: str = Field(pattern=HEX)
    accent: str = Field(pattern=HEX)


class Atmosphere(BaseModel):
    color: str = Field(pattern=HEX)
    density: float = Field(ge=0, le=1)


class Rings(BaseModel):
    enabled: bool
    color: str = Field(pattern=HEX)
    tilt: float = Field(ge=TILT[0], le=TILT[1])
    width: float = Field(ge=WIDTH[0], le=WIDTH[1])


class Theme(BaseModel):
    surface: Preset
    palette: Palette
    atmosphere: Atmosphere
    rings: Rings
    glow: float = Field(ge=0, le=1)


def _theme(surface, primary, secondary, accent, atmo, density, rings, ring_color,
           tilt, glow, width=0.55) -> dict:
    return {
        "surface": surface,
        "palette": {"primary": primary, "secondary": secondary, "accent": accent},
        "atmosphere": {"color": atmo, "density": density},
        "rings": {"enabled": rings, "color": ring_color, "tilt": float(tilt), "width": width},
        "glow": glow,
    }


# Hand-tuned looks for the fixed planets. Violet stays the galaxy's own colour
# (the core), so each planet gets a contrasting, recognisable hue.
_CORE = {
    "family":    _theme("verdant", "#e8a25a", "#7a3f1d", "#ffd7a3", "#ffb878", 0.55, False, "#ffcf99", 12, 0.45),
    "friends":   _theme("ocean",   "#3fb8c9", "#12406b", "#a6f0ff", "#7fe3ff", 0.6,  True,  "#9fe9f5", 22, 0.4),
    "work":      _theme("rocky",   "#8a93b8", "#2b3150", "#d5dcff", "#a9b4ff", 0.35, True,  "#c7cde6", -14, 0.3),
    "people":    _theme("gas",     "#b98cf0", "#4a2a7a", "#eadbff", "#c9a8ff", 0.5,  False, "#d6c2ff", 8, 0.35),
    "occasions": _theme("gas",     "#f06a8a", "#6b1838", "#ffc2d1", "#ff8fab", 0.55, True,  "#ffb3c6", 28, 0.5),
    "places":    _theme("desert",  "#d9a55b", "#7a4a22", "#ffe2a8", "#f0c47a", 0.4,  False, "#f5d6a0", 0, 0.3),
    "items":     _theme("crystal", "#6fd6a8", "#145a4a", "#c8ffe8", "#8ff0c8", 0.45, False, "#b5f5dc", 0, 0.45),
}


def default_theme(planet_id: str) -> dict:
    """The look a planet has until the user changes it — fixed for the core
    planets, derived from a hash of the id for learned ones (stable across runs)."""
    if planet_id in _CORE:
        return copy.deepcopy(_CORE[planet_id])
    d = hashlib.sha1(planet_id.encode()).digest()
    hue = d[0] / 255
    surface = PRESETS[d[1] % len(PRESETS)]
    primary = hls_to_hex(hue, 0.6, 0.62)
    return _theme(
        surface, primary, hls_to_hex(hue + 0.04, 0.24, 0.55), hls_to_hex(hue - 0.03, 0.85, 0.8),
        hls_to_hex(hue, 0.72, 0.7), round(0.3 + (d[2] / 255) * 0.4, 2),
        d[3] % 3 == 0, hls_to_hex(hue + 0.08, 0.78, 0.45),
        round(-40 + (d[4] / 255) * 80), round(0.25 + (d[5] / 255) * 0.3, 2),
    )


def _clamp(v, lo, hi):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return None
    return float(min(hi, max(lo, v)))


def _bool(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.strip().lower() in ("yes", "true", "on", "1"):
        return True
    if isinstance(v, str) and v.strip().lower() in ("no", "false", "off", "0"):
        return False
    return None


def clamp_patch(raw) -> dict:
    """Lenient: keep only whitelisted keys with usable values, coerced and
    clamped. Anything else (unknown keys, bad presets, junk) is dropped."""
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    s = raw.get("surface")
    if isinstance(s, str) and s.strip().lower() in PRESETS:
        out["surface"] = s.strip().lower()

    def sub(key, spec):
        v = raw.get(key)
        if not isinstance(v, dict):
            return
        got = {}
        for k, kind in spec.items():
            if k not in v:
                continue
            if kind == "color":
                c = coerce_color(v[k])
            elif kind == "bool":
                c = _bool(v[k])
            else:
                c = _clamp(v[k], *kind)
            if c is not None:
                got[k] = c
        if got:
            out[key] = got

    sub("palette", {"primary": "color", "secondary": "color", "accent": "color"})
    sub("atmosphere", {"color": "color", "density": (0.0, 1.0)})
    sub("rings", {"enabled": "bool", "color": "color", "tilt": TILT, "width": WIDTH})
    if "glow" in raw:
        g = _clamp(raw["glow"], 0.0, 1.0)
        if g is not None:
            out["glow"] = g
    return out


def apply_patch(theme: dict, patch: dict) -> dict:
    out = copy.deepcopy(theme)
    for k, v in patch.items():
        if isinstance(v, dict):
            out[k] = {**out.get(k, {}), **v}
        else:
            out[k] = v
    return Theme(**out).model_dump()


class ThemeStore:
    """Overrides only, in one JSON file written atomically. Missing or corrupt
    ⇒ every planet has its default theme."""

    def __init__(self, path: Path | str):
        self.path = Path(path).expanduser()

    def _read(self) -> dict:
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            themes = doc.get("themes", {})
            return {k: Theme(**v).model_dump() for k, v in themes.items()
                    if isinstance(k, str) and _PLANET_ID.match(k)}
        except Exception:
            return {}

    def _write(self, themes: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"version": 1, "themes": themes}, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def overrides(self) -> dict:
        return self._read()

    def resolved(self, planet_id: str, overrides: dict | None = None) -> dict:
        o = self._read() if overrides is None else overrides
        return copy.deepcopy(o[planet_id]) if planet_id in o else default_theme(planet_id)

    def put(self, planet_id: str, theme: dict) -> dict:
        if not _PLANET_ID.match(planet_id or ""):
            raise ValueError(f"bad planet id: {planet_id!r}")
        t = Theme(**theme).model_dump()
        themes = self._read()
        themes[planet_id] = t
        if len(themes) > MAX_THEMES:
            raise ValueError("too many themes")
        self._write(themes)
        return t

    def reset(self, planet_id: str) -> None:
        themes = self._read()
        if themes.pop(planet_id, None) is not None:
            self._write(themes)
