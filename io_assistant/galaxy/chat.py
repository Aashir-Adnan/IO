"""Restyling a galaxy planet from chat ("make the family planet warmer").

Everything here is deterministic Python. The model's only part is
`backend.propose_theme` (a structured *proposal*, the planning role); this
module decides whether a turn is a restyle (`theme_precheck`), which planet it
means (`match_planet`), reads the explicit words itself (`keyword_patch`), and
the orchestrator clamps and merges both before anything is written.
See docs/superpowers/specs/2026-12-13-galaxy-map-design.md §4.
"""
from __future__ import annotations

import re

from io_assistant.galaxy.themes import (
    NAMED_COLORS, PRESETS, clamp_patch, hex_to_hls, hls_to_hex,
)

__all__ = ["describe", "keyword_patch", "match_planet", "theme_precheck", "wants_reset"]

_VERB = re.compile(
    r"\b(make|turn|give|change|set|paint|colou?r|recolou?r|restyle|style|add|remove|"
    r"reset|put|switch|use|let|want|should|update|tweak|dress)\b", re.I)
_PLANET_WORD = re.compile(r"\b(planet|planets|galaxy)\b", re.I)
_NOT_A_RESTYLE = re.compile(r"\b(remember|note|notes|remind|reminder|todo|to-do)\b", re.I)
_QUESTION = re.compile(
    r"^\s*(what|which|who|whom|whose|where|when|why|how|is|are|was|were|do|does|did|"
    r"has|have|any|show me)\b", re.I)
_POLITE = re.compile(r"^\s*(can|could|would|will)\s+you\b|^\s*please\b", re.I)

_PRESET_WORDS = {
    "desert": r"desert|sand|sandy|dunes?|arid|dusty",
    "ice": r"ice|icy|frozen|snow|snowy|arctic|glacial|glacier|frosty|frost",
    "lava": r"lava|volcanic|volcano|fire|fiery|molten|magma|inferno",
    "ocean": r"ocean|oceanic|sea|water|watery|aquatic|waves?",
    "gas": r"gas|gassy|gas giant|jovian|stormy|cloudy|swirly|banded",
    "rocky": r"rock|rocky|stone|stony|barren|cratered|moon-like|lunar",
    "crystal": r"crystal|crystalline|gem|gems|glass|glassy|diamond|jewel",
    "verdant": r"verdant|jungle|forest|lush|earth-like|earthy|garden|leafy|overgrown",
}
_PRESET_RE = {k: re.compile(rf"\b({v})\b", re.I) for k, v in _PRESET_WORDS.items()}
_PRESET_COLOR = {
    "desert": "#d8a85e", "ice": "#bfe9ff", "lava": "#ff5a1f", "ocean": "#2f7fd8",
    "gas": "#c98bff", "rocky": "#8d8478", "crystal": "#7fe8ff", "verdant": "#4fbf5a",
}
_LOOK = re.compile(
    r"\b(look|looks|theme|themed|colou?rs?|surface|rings?|glow|glowing|aesthetic|vibe|"
    r"style|palette|atmosphere|warmer|cooler|warm|cool|brighter|dimmer)\b|"
    + "|".join(rf"\b({v})\b" for v in _PRESET_WORDS.values()), re.I)

_WARM = re.compile(r"\b(warmer|warm|cozier|cosier|sunnier|toastier)\b", re.I)
_COOL = re.compile(r"\b(cooler|cool|colder|chillier)\b", re.I)
_RINGS = re.compile(r"\brings?\b", re.I)
_RINGS_OFF = re.compile(r"\b(no|remove|without|drop|lose|hide|take off|get rid of)\b[^.]*?\brings?\b", re.I)
_GLOW_OFF = re.compile(r"\b(no|without|remove|turn off)\b[^.]*?\bglow\b", re.I)
_GLOW_UP = re.compile(r"\b(glow more|more glow|brighter|glowier|shinier|stronger glow|"
                      r"glow brighter|more radiant|radiant|luminous)\b", re.I)
_GLOW_DOWN = re.compile(r"\b(dimmer|dim|less glow|glow less|subtler|subtle|softer glow|"
                        r"weaker glow|fainter)\b", re.I)
_ATMO_UP = re.compile(r"\b(thicker atmosphere|more atmosphere|hazy|haze|misty|foggy|"
                      r"denser atmosphere)\b", re.I)
_ATMO_DOWN = re.compile(r"\b(no atmosphere|thin atmosphere|thinner atmosphere|"
                        r"less atmosphere|clear skies)\b", re.I)
_DARKER = re.compile(r"\b(darker|deeper|moodier|duskier)\b", re.I)
_LIGHTER = re.compile(r"\b(lighter|paler|brighter colou?rs?|lighten)\b", re.I)
_VIVID = re.compile(r"\b(vivid|more vivid|saturated|bolder|bold|punchier|more colou?rful|neon)\b", re.I)
_MUTED = re.compile(r"\b(muted|duller|desaturated|subdued|washed out|less colou?rful|greyer|grayer)\b", re.I)
_PASTEL = re.compile(r"\b(pastel|softer colou?rs?)\b", re.I)
# (lightness ×/+, saturation +) per tone word — a lookup, not a model call
_TONES = ((_PASTEL, 0.14, -0.25), (_DARKER, -0.14, 0.0), (_LIGHTER, 0.12, 0.0),
          (_VIVID, 0.0, 0.22), (_MUTED, 0.0, -0.25))
SURFACE_PHRASE = {
    "rocky": "rocky", "gas": "a gas giant", "ice": "icy", "desert": "a desert world",
    "ocean": "an ocean world", "lava": "volcanic", "crystal": "crystalline", "verdant": "lush and green",
}
_RESET = re.compile(r"\b(reset|default|defaults|original|undo)\b|back to (normal|how it was)", re.I)

_WARM_HUE, _COOL_HUE = 0.07, 0.62
# colour names, longest first so "dark blue" beats "blue"
_COLOR_RE = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in sorted(NAMED_COLORS, key=len, reverse=True)) + r")\b",
    re.I)


def _terms(p: dict) -> list[str]:
    tail = p["id"].split(":", 1)[-1].replace("_", " ")
    return [t.lower() for t in {p["label"], tail, *(p.get("synonyms") or [])} if t]


def _has_term(text: str, term: str) -> bool:
    return re.search(rf"\b{re.escape(term)}\b", text, re.I) is not None


def match_planet(text: str, planets: list[dict]) -> dict | None:
    """The planet the utterance names: the longest label/synonym hit wins."""
    best, best_len = None, 0
    for p in planets:
        for t in _terms(p):
            if len(t) > best_len and _has_term(text, t):
                best, best_len = p, len(t)
    return best


def theme_precheck(text: str, planets: list[dict]) -> bool:
    """Is this turn a request to restyle a planet? No model involved."""
    t = (text or "").strip()
    if not t or _NOT_A_RESTYLE.search(t):
        return False
    if not _POLITE.search(t) and (_QUESTION.search(t) or t.endswith("?")):
        return False
    if not _VERB.search(t):
        return False
    if _PLANET_WORD.search(t):
        return True
    return bool(_LOOK.search(t)) and match_planet(t, planets) is not None


def wants_reset(text: str) -> bool:
    return bool(_RESET.search(text or ""))


def _rotate(hexc: str, target: float, k: float = 0.4, sat: float = 0.06) -> str:
    h, l, s = hex_to_hls(hexc)
    d = ((target - h + 0.5) % 1.0) - 0.5          # shortest way round the wheel
    return hls_to_hex(h + d * k, l, s + sat)


def _derive(primary: str) -> dict:
    """A full palette (+ atmosphere/ring colours) from one colour."""
    h, l, s = hex_to_hls(primary)
    return {
        "palette": {"primary": primary,
                    "secondary": hls_to_hex(h + 0.03, max(0.1, l * 0.4), s * 0.9),
                    "accent": hls_to_hex(h - 0.02, min(0.9, l + 0.28), s * 0.85)},
        "atmosphere": {"color": hls_to_hex(h, min(0.85, l + 0.15), s)},
        "rings": {"color": hls_to_hex(h + 0.05, 0.78, s * 0.6)},
    }


def _merge(a: dict, b: dict) -> dict:
    out = {**a}
    for k, v in b.items():
        out[k] = {**out.get(k, {}), **v} if isinstance(v, dict) else v
    return out


def keyword_patch(text: str, current: dict) -> dict:
    """The explicit words in the request, turned into a theme patch."""
    t = text or ""
    patch: dict = {}
    preset = next((k for k, rx in _PRESET_RE.items() if rx.search(t)), None)
    if preset:
        patch["surface"] = preset
    preset_words = {w.lower() for rx in _PRESET_RE.values() for w in rx.findall(t)}
    colors = [c.lower() for c in _COLOR_RE.findall(t) if c.lower() not in preset_words]
    if colors:
        patch = _merge(patch, _derive(NAMED_COLORS[colors[0]]))
        if len(colors) > 1:
            patch["palette"]["accent"] = NAMED_COLORS[colors[1]]
    elif preset:
        patch = _merge(patch, _derive(_PRESET_COLOR[preset]))

    warm, cool = bool(_WARM.search(t)), bool(_COOL.search(t))
    if warm != cool:
        base = _merge(current, patch)
        target = _WARM_HUE if warm else _COOL_HUE
        patch = _merge(patch, {
            "palette": {k: _rotate(v, target) for k, v in base["palette"].items()},
            "atmosphere": {"color": _rotate(base["atmosphere"]["color"], target)},
            "rings": {"color": _rotate(base["rings"]["color"], target)},
        })

    for rx, dl, ds in _TONES:
        if rx.search(t):
            base = _merge(current, patch)

            def tone(c, dl=dl, ds=ds):
                h, l, s_ = hex_to_hls(c)
                return hls_to_hex(h, l + dl, s_ + ds)
            patch = _merge(patch, {
                "palette": {k: tone(v) for k, v in base["palette"].items()},
                "atmosphere": {"color": tone(base["atmosphere"]["color"])},
            })
            break
    if _RINGS.search(t):
        patch = _merge(patch, {"rings": {"enabled": not _RINGS_OFF.search(t)}})
    g = current.get("glow", 0.4)
    if _GLOW_OFF.search(t):
        patch["glow"] = 0.0
    elif _GLOW_UP.search(t):
        patch["glow"] = min(1.0, g + 0.25)
    elif _GLOW_DOWN.search(t):
        patch["glow"] = max(0.0, g - 0.25)
    d = current.get("atmosphere", {}).get("density", 0.5)
    if _ATMO_DOWN.search(t):
        patch = _merge(patch, {"atmosphere": {"density": max(0.0, d - 0.3)}})
    elif _ATMO_UP.search(t):
        patch = _merge(patch, {"atmosphere": {"density": min(1.0, d + 0.3)}})
    return clamp_patch(patch)


_ASKS_FOR_LOOK = re.compile(
    r"\b(look|looks|surface|theme|themed|style|styled|world|like|vibe|feel|aesthetic|"
    r"texture|terrain|make ?over|redesign)\b", re.I)


def merge_patches(model: dict, words: dict, text: str = "") -> dict:
    """The model's proposal, with the user's explicit words winning. The model
    may only change what kind of world it is (`surface`) when the user asked
    about the look — "make it blue" never turns a desert into ice."""
    if "surface" in model and not _ASKS_FOR_LOOK.search(text or ""):
        model = {k: v for k, v in model.items() if k != "surface"}
    return _merge(model, words)


def describe(text: str, old: dict, new: dict) -> str:
    """What changed, in a few words (deterministic, for the reply)."""
    bits = []
    if new["surface"] != old["surface"]:
        bits.append(SURFACE_PHRASE.get(new["surface"], new["surface"]))
    if new["palette"] != old["palette"]:
        names = [c.lower() for c in _COLOR_RE.findall(text or "")]
        if names:
            bits.append(" and ".join(dict.fromkeys(names[:2])))
        elif _WARM.search(text or ""):
            bits.append("warmer")
        elif _COOL.search(text or ""):
            bits.append("cooler")
        elif any(rx.search(text or "") for rx, _, _ in _TONES):
            word = next(m.group(0).lower() for rx, _, _ in _TONES if (m := rx.search(text or "")))
            bits.append(word if word.endswith(("er", "ed")) or " " in word else f"more {word}" if word in ("vivid", "saturated") else word)
        elif not bits:
            bits.append("recoloured")
    if new["rings"]["enabled"] != old["rings"]["enabled"]:
        bits.append("ringed" if new["rings"]["enabled"] else "ringless")
    if new["glow"] > old["glow"]:
        bits.append("glowing brighter")
    elif new["glow"] < old["glow"]:
        bits.append("glowing softer")
    if new["atmosphere"]["density"] != old["atmosphere"]["density"]:
        bits.append("hazier" if new["atmosphere"]["density"] > old["atmosphere"]["density"]
                    else "clearer")
    if not bits:
        return "restyled"
    return bits[0] if len(bits) == 1 else ", ".join(bits[:-1]) + " and " + bits[-1]


PRESET_LIST = ", ".join(PRESETS)
