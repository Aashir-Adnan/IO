"""The microphone, for the wake word. A thin wrapper over sounddevice: 16 kHz
mono int16 in 80 ms blocks, handed to a callback. Nothing is written anywhere."""
from __future__ import annotations

from typing import Callable, Protocol

import numpy as np

from io_assistant.wake.features import FRAME

__all__ = ["MicUnavailable", "AudioSource", "MicSource"]


class MicUnavailable(Exception):
    """No microphone, or the OS/audio server refused it. ``str(e)`` is the
    short reason shown (quietly) in the indicator."""


class AudioSource(Protocol):
    def start(self, on_audio: Callable[[np.ndarray], None]) -> None: ...
    def stop(self) -> None: ...


class MicSource:
    def __init__(self):
        self._stream = None

    def start(self, on_audio: Callable[[np.ndarray], None]) -> None:
        try:
            import sounddevice as sd
        except Exception as e:  # noqa: BLE001 — missing PortAudio etc.
            raise MicUnavailable("audio input isn't available here") from e

        def cb(indata, frames, t, status):  # PortAudio thread: hand off, never block
            on_audio(np.array(indata[:, 0], dtype=np.int16))

        try:
            self._stream = sd.InputStream(samplerate=16000, channels=1, dtype="int16",
                                          blocksize=FRAME, callback=cb)
            self._stream.start()
        except Exception as e:  # noqa: BLE001 — no device, permission denied, busy
            self._stream = None
            raise MicUnavailable("no microphone available (or access was denied)") from e

    def stop(self) -> None:
        s, self._stream = self._stream, None
        if s is not None:
            try:
                s.stop()
                s.close()
            except Exception:  # noqa: BLE001
                pass
