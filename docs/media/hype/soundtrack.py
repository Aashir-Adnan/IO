"""Synthesise the 20 s "Event Horizon" soundtrack (no samples, no licensed music).

    .venv/bin/python docs/media/hype/soundtrack.py out.wav

Cues follow scene.html's timeline: a drone that rises while memories fall in,
a soft hit as each one is swallowed, the big hit + silence on the flash, a sub
tail under "NOTHING ESCAPES.", a heartbeat pulse under the byte stream, a pad
swell over the app, the final hit on the end card, ring out."""
from __future__ import annotations

import sys
import wave

import numpy as np

SR = 44100
DUR = 20.0
N = int(SR * DUR)
t = np.arange(N) / SR
rng = np.random.default_rng(7)


def seg(a: float, b: float) -> np.ndarray:
    return np.clip((t - a) / (b - a), 0, 1)


def at(t0: float, length: float) -> tuple[slice, np.ndarray]:
    i0 = int(t0 * SR); n = min(int(length * SR), N - i0)
    return slice(i0, i0 + n), np.arange(n) / SR


def note(f: float) -> float:          # semitones from A2
    return 110.0 * 2 ** (f / 12)


def lowpass(x: np.ndarray, cutoff: float) -> np.ndarray:
    # FFT brick-ish lowpass with a soft knee (fine for noise beds)
    X = np.fft.rfft(x); fr = np.fft.rfftfreq(len(x), 1 / SR)
    X *= 1 / (1 + (fr / cutoff) ** 4)
    return np.fft.irfft(X, len(x))


L = np.zeros(N); R = np.zeros(N)


def add(sl: slice, sig: np.ndarray, pan: float = 0.0) -> None:
    L[sl] += sig * np.sqrt((1 - pan) / 2) * 1.414
    R[sl] += sig * np.sqrt((1 + pan) / 2) * 1.414


# ── drone (0–7.6 s): A1 + E2, additive saw whose brightness rises ───────────
bright = 0.25 + 0.6 * seg(1.0, 7.4) ** 2
env = seg(0.0, 2.5) * (0.35 + 0.65 * seg(2.5, 7.4) ** 1.5) * (1 - seg(7.45, 7.6))
dr = np.zeros(N)
for f0, w in ((55.0, 1.0), (82.41, 0.55), (55.3, 0.6)):
    for n in range(1, 14):
        dr += w * (bright ** (n - 1)) / n * np.sin(2 * np.pi * f0 * n * t + n * 0.7)
dr *= env * 0.22
L += dr; R += np.roll(dr, 220)

# riser noise into the flash
noise = lowpass(rng.standard_normal(N), 2500)
rise = seg(5.6, 7.5) ** 3 * (1 - seg(7.5, 7.55))
L += noise * rise * 0.10; R += np.roll(noise, 500) * rise * 0.10

# ── a soft hit as each memory is swallowed (matches FRAGS in scene.html) ────
for i in range(9):
    t0 = 2.5 + i * 0.42; dur = 3.0 + (i % 4) * 0.35
    th = t0 + dur * 0.88
    if th >= 7.5:
        continue
    sl, tt = at(th, 0.6)
    f = 140 * np.exp(-tt * 9) + 45
    sig = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt * 7) * 0.32
    add(sl, sig, pan=(-0.5 if i % 2 else 0.5))

# ── the flash: big hit, then silence ───────────────────────────────────────
def boom(t0: float, gain: float, decay: float, crash: float) -> None:
    sl, tt = at(t0, 4.0)
    f = 95 * np.exp(-tt * 6) + 32
    sub = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt / decay)
    cr = lowpass(rng.standard_normal(len(tt)), 6000) * np.exp(-tt * 3.2) * crash
    add(sl, gain * (sub + cr))

boom(7.5, 0.95, 1.1, 0.35)

# sub tail under the title (8.1–10.8)
sl, tt = at(8.1, 2.9)
add(sl, np.sin(2 * np.pi * 36.7 * tt) * np.minimum(tt / 0.4, 1) * np.exp(-tt * 0.5) * 0.30)

# ── heartbeat pulse under the byte stream (10.8–13) ───────────────────────────
for k, tb in enumerate(np.arange(10.85, 12.9, 0.5)):
    for dt_, g in ((0.0, 1.0), (0.16, 0.6)):
        sl, tt = at(tb + dt_, 0.4)
        f = 70 * np.exp(-tt * 14) + 42
        add(sl, np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt * 11) * 0.45 * g)
# data blips as the bytes curl back
for k in range(18):
    tb = 10.9 + k * 0.11
    sl, tt = at(tb, 0.05)
    add(sl, np.sin(2 * np.pi * (1800 + 90 * (k % 5)) * tt) * np.exp(-tt * 90) * 0.05,
        pan=0.7 - k * 0.07)

# ── pad swell over the app (12.9–16.8), then the end-card chord ─────────────
def pad(chord: list[int], t0: float, t1: float, attack: float, gain: float, release: float) -> None:
    sl, tt = at(t0, t1 - t0 + release)
    length = t1 - t0
    e = np.minimum(tt / attack, 1) ** 2 * np.where(tt < length, 1.0, np.exp(-(tt - length) / (release / 4)))
    for j, semi in enumerate(chord):
        f = note(semi)
        for det, pan in ((-0.12, -0.6), (0.12, 0.6)):
            ff = f * 2 ** (det / 12)
            sig = (np.sin(2 * np.pi * ff * tt) + 0.3 * np.sin(4 * np.pi * ff * tt + 1)) * e * gain / len(chord)
            add(sl, sig, pan=pan)

pad([0, 7, 12, 15, 19], 12.9, 16.8, 3.0, 0.42, 0.4)       # A minor (add 9th colour above)
# typing ticks while the question is typed (13.0–14.7)
for k, tb in enumerate(np.arange(13.05, 14.7, 0.085)):
    sl, tt = at(tb, 0.03)
    add(sl, lowpass(rng.standard_normal(len(tt)), 5000) * np.exp(-tt * 200) * 0.05, pan=0.2)

boom(16.8, 1.0, 1.6, 0.25)
pad([0, 7, 12, 16, 19, 24], 16.8, 18.6, 0.05, 0.55, 1.4)  # resolves to A major
# a high bell on the logo
sl, tt = at(17.1, 2.8)
add(sl, (np.sin(2 * np.pi * 1760 * tt) + 0.4 * np.sin(2 * np.pi * 2640 * tt)) * np.exp(-tt * 1.6) * 0.06)

# ── space: a light multi-tap echo, then master ─────────────────────────────
for d, g in ((0.113, 0.28), (0.241, 0.2), (0.377, 0.14), (0.53, 0.09)):
    k = int(d * SR)
    L[k:] += g * R[:-k]; R[k:] += g * L[:-k] * 0.9
fade = 1 - seg(19.4, 19.95)
L *= fade; R *= fade
mix = np.stack([L, R], 1)
mix = np.tanh(mix / np.abs(mix).max() * 1.4) / np.tanh(1.4) * 0.89   # gentle glue, ~-1 dBFS
pcm = (mix * 32767).astype("<i2")

with wave.open(sys.argv[1] if len(sys.argv) > 1 else "soundtrack.wav", "wb") as w:
    w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())
