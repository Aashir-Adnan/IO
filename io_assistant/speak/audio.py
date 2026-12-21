"""Deterministic audio post-processing for speech (no model, pure numpy).

Pitch is a resample: the samples are untouched and the WAV header declares a
higher/lower sample rate, which is exactly what resampling does (and free).
The tempo change that comes with it is cancelled upstream by asking the engine
for `speed / ratio` (see pipeline.py)."""
from __future__ import annotations

import io
import wave

import numpy as np

__all__ = ["to_wav", "from_wav", "apply_volume", "pitch_ratio", "assemble"]


def pitch_ratio(semitones: float) -> float:
    return float(2.0 ** (semitones / 12.0))


def apply_volume(x: np.ndarray, gain: float) -> np.ndarray:
    return np.clip(x * np.float32(gain), -1.0, 1.0).astype(np.float32)


def assemble(chunks: list[np.ndarray], rate: int, gaps: list[float]) -> np.ndarray:
    """Join `chunks`, putting gaps[i] seconds of silence after chunk i."""
    if not chunks:
        return np.zeros(int(rate * 0.05), dtype=np.float32)
    parts: list[np.ndarray] = []
    for i, c in enumerate(chunks):
        parts.append(np.asarray(c, dtype=np.float32))
        if i < len(chunks) - 1:
            parts.append(np.zeros(int(rate * gaps[i]), dtype=np.float32))
    return np.concatenate(parts)


def to_wav(x: np.ndarray, rate: int, *, pitch_ratio: float = 1.0) -> bytes:
    pcm = (np.clip(x, -1.0, 1.0) * 32767.0).astype(np.int16)
    out = io.BytesIO()
    with wave.open(out, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(max(1000, round(rate * pitch_ratio)))
        wf.writeframes(pcm.tobytes())
    return out.getvalue()


def from_wav(data: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(data), "rb") as wf:
        rate, width, chans = wf.getframerate(), wf.getsampwidth(), wf.getnchannels()
        raw = wf.readframes(wf.getnframes())
    if width != 2:
        raise ValueError("only 16-bit PCM WAV is supported")
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32767.0
    if chans > 1:
        x = x.reshape(-1, chans).mean(axis=1)
    return x, rate
