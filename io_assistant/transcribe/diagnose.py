"""Deterministic checks on a recording, so a failing voice path can be pinned on a
step: is there audio at all, is it too quiet, is it clipping, how much of it is
speech. Plain numpy (RMS / peak / frame energy) — no model."""
from __future__ import annotations

import numpy as np

__all__ = ["analyze", "MESSAGES"]

SR = 16_000
_DEAD_PEAK = 1e-4        # below this the mic is delivering digital silence
_QUIET_PEAK = 0.02       # below this nobody can be understood
_CLIP = 0.99
_CLIP_RATIO = 0.01       # more than 1 % of samples at full scale = clipping
_FRAME = 320             # 20 ms

MESSAGES = {
    "no_audio": "No audio from the microphone.",
    "too_quiet": "The audio is too quiet — check the microphone or move closer.",
    "clipping": "The audio is too loud and distorting — lower the microphone level.",
    "ok": "The audio looks fine.",
}


def analyze(x: np.ndarray) -> dict:
    x = np.asarray(x, dtype=np.float32)
    n = x.size
    if n == 0 or float(np.abs(x).max()) < _DEAD_PEAK:
        return {"verdict": "no_audio", "message": MESSAGES["no_audio"], "seconds": round(n / SR, 2),
                "peak": 0.0, "rms": 0.0, "clipped": 0.0, "speech_ratio": 0.0}
    peak = float(np.abs(x).max())
    rms = float(np.sqrt((x ** 2).mean()))
    clipped = float((np.abs(x) >= _CLIP).mean())
    frames = x[: n // _FRAME * _FRAME].reshape(-1, _FRAME)
    e = np.sqrt((frames ** 2).mean(axis=1)) if len(frames) else np.zeros(1)
    floor = float(np.quantile(e, 0.1))
    speech = float((e > max(0.01, 4 * floor)).mean())
    verdict = "clipping" if clipped > _CLIP_RATIO else "too_quiet" if peak < _QUIET_PEAK else "ok"
    return {"verdict": verdict, "message": MESSAGES[verdict], "seconds": round(n / SR, 2),
            "peak": round(peak, 4), "rms": round(rms, 4), "clipped": round(clipped, 4),
            "speech_ratio": round(speech, 3)}
