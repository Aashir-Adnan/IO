"""Streaming "Hey IO" detector: frames in, hits out. Pure compute — no audio
device, no files, no network, nothing logged.

An energy gate keeps the always-on cost near zero in a quiet room: while the
input stays below the speech level the features are not computed at all (the
last ~2 s of frames wait in memory and are replayed through the feature
stream the moment something louder arrives).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from io_assistant.wake.features import FRAME, WINDOW, FeatureStream
from io_assistant.wake.head import Head

__all__ = ["WakeDetector", "Hit"]

_REPLAY = WINDOW + 10          # frames of context to rebuild when speech starts
_REFRACTORY = 25               # frames (2 s) of silence after a hit
_MIN_RMS = 60.0                # int16 units; below this is never speech
_GATE_RATIO = 2.5              # speech must be this many times the room's noise floor


@dataclass
class Hit:
    score: float
    frame: int                 # index of the frame the hit fired on


class WakeDetector:
    def __init__(self, head: Head, *, threshold: float = 0.5, gate: bool = True):
        self._head = head
        self.threshold = threshold
        self._gate = gate
        self._stream = FeatureStream()
        self._recent: deque = deque(maxlen=_REPLAY)
        self._quiet_run = 10 ** 6          # frames since the last loud frame
        self._floor: float | None = None   # the room's noise level, learned as it goes
        self._cool = 0
        self.frame = 0
        self.processed = 0                 # frames that went through the models

    def reset(self) -> None:
        """Forget audio context (after a pause: never score across the gap)."""
        self._stream = FeatureStream()
        self._recent.clear()
        self._quiet_run = 10 ** 6
        self._cool = 0

    def _loud(self, f: np.ndarray) -> bool:
        """Speech-level frame? The floor falls fast to quieter sound and climbs
        slowly, so a steady hum (fan, laptop mic hiss) never opens the gate."""
        rms = float(np.sqrt(np.mean(np.square(f.astype(np.float32)))))
        if self._floor is None:
            self._floor = rms
        fl = self._floor
        loud = rms > max(_MIN_RMS, _GATE_RATIO * fl)
        if rms < fl:
            self._floor = fl + 0.3 * (rms - fl)
        else:
            self._floor = fl + (0.001 if loud else 0.01) * (rms - fl)
        return loud

    def feed_frame(self, f: np.ndarray) -> Hit | None:
        """One FRAME (1280 samples) of int16 audio."""
        self.frame += 1
        loud = self._loud(f) if self._gate else True
        self._quiet_run = 0 if loud else self._quiet_run + 1
        if self._cool > 0:
            self._cool -= 1
        if self._gate and self._quiet_run > _REPLAY:
            self._recent.append(f)             # idle: just remember it
            return None
        pending = list(self._recent) if self._recent else []
        self._recent.clear()
        for old in pending:                    # rebuild context, no scoring
            self._stream.feed(old)
            self.processed += 1
        self._stream.feed(f)
        self.processed += 1
        if self._cool > 0:
            return None
        s = self._head.score(self._stream.window())
        if s >= self.threshold:
            self._cool = _REFRACTORY
            return Hit(s, self.frame)
        return None

    def feed(self, samples: np.ndarray) -> list[Hit]:
        """Any length of int16 audio; leftovers wait for the next call."""
        buf = getattr(self, "_carry", np.zeros(0, np.int16))
        buf = np.concatenate([buf, samples.astype(np.int16)])
        hits: list[Hit] = []
        n = len(buf) // FRAME
        for i in range(n):
            h = self.feed_frame(buf[i * FRAME:(i + 1) * FRAME])
            if h:
                hits.append(h)
        self._carry = buf[n * FRAME:]
        return hits
