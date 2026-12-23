"""Confirm step: after the loose acoustic trigger, Whisper tiny.en transcribes
the last ~2 s and the text must END with the wake phrase (wake/phrases.py).
Runs only on triggers (a handful an hour), on the CPU, with the model freed
again after a few idle minutes. The audio stays in memory; the transcript is
used for the yes/no and dropped, never logged."""
from __future__ import annotations

import threading
import time
from typing import Protocol

import numpy as np

from io_assistant.wake.assets import ConfirmModel
from io_assistant.wake.phrases import confirms

__all__ = ["Verifier", "WhisperVerifier"]

PROMPT = "Hey, I.O."    # the letters I and O; biases Whisper to spell them that way; confirms() rejects echoes


class Verifier(Protocol):
    def confirm(self, samples: np.ndarray) -> bool: ...
    def ready(self) -> bool: ...
    def maybe_unload(self) -> None: ...


class WhisperVerifier:
    def __init__(self, model: ConfirmModel, *, threads: int = 2, idle_unload_s: int = 300):
        self._model = model
        self._threads = threads
        self._idle = idle_unload_s
        self._whisper = None
        self._last = 0.0
        self._lock = threading.Lock()

    def ready(self) -> bool:
        return self._model.ready()

    def _load(self):
        if self._whisper is None:
            from faster_whisper import WhisperModel

            self._whisper = WhisperModel(str(self._model.dir), device="cpu", compute_type="int8",
                                         cpu_threads=self._threads)
        return self._whisper

    def transcribe(self, samples: np.ndarray) -> str:
        with self._lock:
            m = self._load()
            self._last = time.monotonic()
            segs, _ = m.transcribe(samples.astype(np.float32) / 32768.0, language="en", beam_size=1,
                                   condition_on_previous_text=False, vad_filter=False,
                                   initial_prompt=PROMPT)
            return " ".join(s.text for s in segs).strip()

    def confirm(self, samples: np.ndarray) -> bool:
        try:
            return confirms(self.transcribe(samples))
        except Exception:  # noqa: BLE001 — a broken model must not become a wake
            return False

    def maybe_unload(self) -> None:
        with self._lock:
            if self._whisper is not None and time.monotonic() - self._last > self._idle:
                self._whisper = None
