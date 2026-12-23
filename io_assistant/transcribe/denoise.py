"""Noise suppression for speech-to-text: spectral gating, plain numpy (no model,
no dependency, nothing downloaded). The noise floor of a stretch of audio is
read off its quietest frames; each frequency bin is then attenuated by a smooth
Wiener-style gain so steady noise (fans, hum, hiss) drops and speech passes.
Deterministic signal processing — see .claude/rules/llm-boundaries.md."""
from __future__ import annotations

import numpy as np

__all__ = ["denoise"]

_N, _HOP = 512, 128          # 32 ms window, 8 ms hop at 16 kHz
_QUIET = 0.2                 # the quietest fifth of the frames define the noise floor
_OVER = 1.5                  # over-subtraction: be firm, speech is far above the floor
_FLOOR = 0.12                # never attenuate a bin below this gain (about -18 dB)


def denoise(x: np.ndarray, noise_from: np.ndarray | None = None) -> np.ndarray:
    """`x`: float32 mono 16 kHz in -1..1. `noise_from`: audio to read the noise
    floor from (default: `x` itself), e.g. the whole recording when `x` is its
    tail. Returns audio of the same length."""
    x = np.asarray(x, dtype=np.float32)
    ref = x if noise_from is None else np.asarray(noise_from, dtype=np.float32)
    if x.size < _N * 2 or ref.size < _N * 2:
        return x
    win = np.hanning(_N).astype(np.float32)
    mag_ref = np.abs(_stft(ref, win))
    energy = (mag_ref ** 2).sum(axis=1)
    quiet = mag_ref[energy <= np.quantile(energy, _QUIET)]
    noise = quiet.mean(axis=0) + quiet.std(axis=0)           # per-bin floor, with headroom

    spec = _stft(x, win)
    mag = np.abs(spec)
    gain = np.clip(1.0 - _OVER * noise / np.maximum(mag, 1e-8), _FLOOR, 1.0)
    k = np.ones(5, dtype=np.float32) / 5                      # smooth over time: fewer "musical" blips
    gain = np.apply_along_axis(lambda g: np.convolve(g, k, mode="same"), 0, gain)
    return _istft(spec * gain, win, x.size)


def _stft(x: np.ndarray, win: np.ndarray) -> np.ndarray:
    pad = np.pad(x, (_N // 2, _N // 2 + _N))
    n = 1 + (len(pad) - _N) // _HOP
    idx = np.arange(_N)[None, :] + _HOP * np.arange(n)[:, None]
    return np.fft.rfft(pad[idx] * win, axis=1)


def _istft(spec: np.ndarray, win: np.ndarray, length: int) -> np.ndarray:
    frames = np.fft.irfft(spec, n=_N, axis=1) * win
    out = np.zeros(_N + _HOP * (len(frames) - 1), dtype=np.float32)
    norm = np.zeros_like(out)
    for i, f in enumerate(frames):
        out[i * _HOP:i * _HOP + _N] += f
        norm[i * _HOP:i * _HOP + _N] += win ** 2
    out /= np.maximum(norm, 1e-8)
    return out[_N // 2:_N // 2 + length].astype(np.float32)
