"""The voice studio's settings: what each knob is, its range, which engine it
applies to, and validation. Python decides what is acceptable — the UI only
renders `describe()`. Deterministic; no model."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

__all__ = ["VoiceSettingsError", "SPECS", "KOKORO_VOICES", "PIPER_CATALOG",
           "defaults", "validate", "describe", "kokoro_voice_label"]


class VoiceSettingsError(ValueError):
    pass


# Kokoro v1.0's English voices (a = American, b = British; f/m = female/male).
KOKORO_VOICES: tuple[str, ...] = (
    "af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica", "af_kore",
    "af_nicole", "af_nova", "af_river", "af_sarah", "af_sky",
    "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_michael",
    "am_onyx", "am_puck", "am_santa",
    "bf_alice", "bf_emma", "bf_isabella", "bf_lily",
    "bm_daniel", "bm_fable", "bm_george", "bm_lewis",
)

# Piper voices offered for download (rhasspy/piper-voices); anything already
# in voices_dir is offered too.
PIPER_CATALOG: tuple[str, ...] = (
    "en_US-hfc_female-medium", "en_US-amy-medium", "en_US-lessac-medium",
    "en_US-libritts_r-medium", "en_US-ryan-medium", "en_US-joe-medium",
    "en_GB-alba-medium", "en_GB-jenny_dioco-medium", "en_GB-northern_english_male-medium",
)

_PIPER_NAME = re.compile(r"^[A-Za-z0-9_\-]{1,60}$")


def kokoro_voice_label(v: str) -> str:
    acc = {"a": "US", "b": "UK"}[v[0]]
    sex = {"f": "female", "m": "male"}[v[1]]
    return f"{v[3:].title()} · {acc} {sex}"


@dataclass(frozen=True)
class Spec:
    key: str
    label: str
    kind: str                          # "float" | "choice" | "voice"
    default: object
    engines: tuple[str, ...] = ("piper", "kokoro")
    lo: float | None = None
    hi: float | None = None
    step: float | None = None
    unit: str = ""
    help: str = ""
    choices: tuple[str, ...] = ()


SPECS: tuple[Spec, ...] = (
    Spec("engine", "Engine", "choice", "piper", choices=("piper", "kokoro"),
         help="Piper is small and quick. Kokoro sounds more natural but is a bigger download."),
    Spec("tts_voice", "Voice", "voice", "en_US-hfc_female-medium", ("piper",)),
    Spec("kokoro_voice", "Voice", "choice", "af_heart", ("kokoro",), choices=KOKORO_VOICES),
    Spec("kokoro_voice_b", "Blend with", "choice", "", ("kokoro",), choices=("",) + KOKORO_VOICES,
         help="Mix a second voice in. Leave empty for a single voice."),
    Spec("kokoro_mix", "Blend amount", "float", 0.0, ("kokoro",), 0.0, 1.0, 0.05,
         help="0 is all of the first voice, 1 is all of the second."),
    Spec("kokoro_model", "Model size", "choice", "fp16", ("kokoro",), choices=("fp16", "int8"),
         help="fp16 is the safer pick for quality; int8 downloads about 70 MB less."),
    Spec("speed", "Speaking speed", "float", 1.0, lo=0.6, hi=1.6, step=0.05, unit="×"),
    Spec("gap_sentence", "Pause after a sentence", "float", 0.18, lo=0.0, hi=1.0, step=0.02, unit="s"),
    Spec("gap_clause", "Pause after a comma", "float", 0.12, lo=0.0, hi=0.6, step=0.02, unit="s"),
    Spec("pitch", "Pitch", "float", 0.0, lo=-4.0, hi=4.0, step=0.25, unit="st",
         help="In semitones. Shifts the whole voice, so keep it small."),
    Spec("volume", "Volume", "float", 1.0, lo=0.2, hi=1.5, step=0.05, unit="×"),
    Spec("noise_scale", "Expressiveness", "float", 0.667, ("piper",), 0.0, 1.0, 0.01,
         help="Piper only. Lower is flatter and steadier, higher is livelier and less predictable."),
    Spec("noise_w_scale", "Rhythm variation", "float", 0.85, ("piper",), 0.0, 1.2, 0.01,
         help="Piper only. How much the timing of syllables varies."),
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
    if s.kind == "choice":
        if v not in s.choices:
            raise VoiceSettingsError(f"{s.key} must be one of {', '.join(c or '(none)' for c in s.choices)}")
        return v
    if not isinstance(v, str) or not _PIPER_NAME.match(v):
        raise VoiceSettingsError(f"{s.key} is not a valid voice name")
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
        "engines": list(s.engines), "min": s.lo, "max": s.hi, "step": s.step,
        "unit": s.unit, "help": s.help, "choices": list(s.choices),
    } for s in SPECS]
