"""The voice studio's settings: which voices IO offers, what each knob is, its
range, and validation. Python decides what is acceptable — the UI only renders
`describe()` / the state built from this. Deterministic; no model.

IO speaks with Kokoro. Four voices only (two women, two men), picked from
Kokoro's English voices by the grades Kokoro's authors publish for each one
(training-data quality and quantity) and by fit: calm, clear, quietly confident.
Speed and volume are the only knobs."""
from __future__ import annotations

import math
from dataclasses import dataclass

__all__ = ["VoiceSettingsError", "SPECS", "BY_KEY", "VOICES", "VOICE_IDS", "DEFAULT_VOICE",
           "PRESETS", "SAMPLE_TEXT", "PREVIEW_MAX_CHARS", "REPLY_MAX_CHARS",
           "defaults", "validate", "describe"]


class VoiceSettingsError(ValueError):
    pass


@dataclass(frozen=True)
class Voice:
    id: str
    name: str
    blurb: str
    gender: str          # "female" | "male"
    accent: str          # "US" | "UK"
    grade: str           # Kokoro's published overall grade for the voice


VOICES: tuple[Voice, ...] = (
    Voice("af_heart", "Heart", "Warm and clear. IO's own voice.", "female", "US", "A"),
    Voice("bf_emma", "Emma", "Calm, crisp and composed.", "female", "UK", "B-"),
    Voice("am_michael", "Michael", "Steady and neutral.", "male", "US", "C+"),
    Voice("am_fenrir", "Fenrir", "Deeper and unhurried.", "male", "US", "C+"),
)
VOICE_IDS: tuple[str, ...] = tuple(v.id for v in VOICES)
DEFAULT_VOICE = "af_heart"

# What every voice's "Play sample" reads: a few sentences in IO's register, with
# a date and a time so the numbers are heard too.
SAMPLE_TEXT = (
    "Hello, I'm IO. I'll keep things calm and clear for you. "
    "Your next meeting is on Tuesday the twenty-second, at half past two, "
    "and you have three things left to do today."
)

PRESETS: tuple[tuple[str, str], ...] = (
    ("Greeting", "Good morning. I looked through your calendar and nothing is clashing today, so you can take your time."),
    ("Long paragraph", "Here is how the week looks. On Monday you have the planning call in the morning and a dentist "
     "appointment after lunch. Tuesday is mostly clear, which is a good moment to finish the report, although Priya "
     "asked whether you could look over her slides before Wednesday, when the whole team meets at ten. Thursday and "
     "Friday are quiet, and I have not found anything that needs you urgently."),
    ("Names & numbers", "Doctor Rivera moved your appointment to Thursday at 14:30. The invoice from Marlowe & Sons is "
     "$1,250, due on the 3rd, and Q3 is up 12 percent."),
)

# The studio's test box: longer than this is refused with a message, never
# shortened. Replies have no cap in the pipeline; the endpoint only refuses
# input so large it can only be a mistake.
PREVIEW_MAX_CHARS = 2000
REPLY_MAX_CHARS = 60000


@dataclass(frozen=True)
class Spec:
    key: str
    label: str
    kind: str                          # "float" | "choice"
    default: object
    lo: float | None = None
    hi: float | None = None
    step: float | None = None
    unit: str = ""
    help: str = ""
    choices: tuple[str, ...] = ()


SPECS: tuple[Spec, ...] = (
    Spec("kokoro_voice", "Voice", "choice", DEFAULT_VOICE, choices=VOICE_IDS),
    Spec("speed", "Speaking speed", "float", 1.0, lo=0.7, hi=1.5, step=0.05, unit="×"),
    Spec("volume", "Volume", "float", 1.0, lo=0.2, hi=1.5, step=0.05, unit="×"),
)
BY_KEY = {s.key: s for s in SPECS}


def defaults() -> dict:
    return {s.key: s.default for s in SPECS}


def _check(s: Spec, v):
    if s.kind == "float":
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise VoiceSettingsError(f"{s.key} must be a number")
        if not (s.lo <= v <= s.hi):
            raise VoiceSettingsError(f"{s.key} must be between {s.lo} and {s.hi}")
        return float(v)
    if v not in s.choices:
        raise VoiceSettingsError(f"{s.key} must be one of {', '.join(s.choices)}")
    return v


def validate(changes: dict) -> dict:
    """Check every key and value; returns the normalised dict or raises."""
    if not isinstance(changes, dict):
        raise VoiceSettingsError("settings must be an object")
    out = {}
    for k, v in changes.items():
        s = BY_KEY.get(k)
        if s is None:
            raise VoiceSettingsError(f"{k} is not a voice setting")
        out[k] = _check(s, v)
    return out


def describe() -> list[dict]:
    return [{
        "key": s.key, "label": s.label, "kind": s.kind, "default": s.default,
        "min": s.lo, "max": s.hi, "step": s.step, "unit": s.unit, "help": s.help,
        "choices": list(s.choices),
    } for s in SPECS]
