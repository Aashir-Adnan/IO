"""Local real-time speech-to-text — a rolling faster-whisper loop.

Fully offline. A `StreamSession` accumulates 16 kHz mono PCM16 and, every time
enough new audio has arrived, re-transcribes the un-committed tail. Segments
that end well before "now" are committed (they rarely change); the last ~2 s
stay provisional, so the visible text keeps correcting itself as you speak —
the same behaviour as the cloud path, without leaving the machine.

Best on a GPU (`large-v3-turbo` runs faster than real time on ~6 GB VRAM); on
CPU the partials lag. Gated by `voice.stt_provider = "whisper-stream"`.
"""
from __future__ import annotations

import os
import threading

from io_assistant.config import Config
from io_assistant.transcribe.denoise import denoise
from io_assistant.transcribe.interface import TranscribeError

__all__ = ["StreamingWhisper", "StreamSession"]

_SR = 16_000
_MIN_NEW_SECONDS = 0.7          # don't re-run until this much new audio arrived
_KEEP_PROVISIONAL_SECONDS = 2.0  # never commit the last 2 s — it still changes
_COVERED_SECONDS = 0.35        # a poll that heard all but this much needs no final pass
_SILENT_RMS = 0.006            # quieter than this is a pause, not speech
_MAX_TAIL_SECONDS = 28.0        # cap the tail we feed the model


def _pick_device() -> tuple[str, str]:
    from io_assistant.transcribe.device import pick

    return pick()


class StreamingWhisper:
    def __init__(self, config: Config, bias=None):
        self._bias = bias        # callable -> initial prompt of the user's known names
        self._model_name = config.voice.whisper_stream_model
        self._config = config
        # leave two cores for the rest of the app (rules/resource-budget.md)
        self._threads = max(2, (os.cpu_count() or 4) - 2)
        self._model = None
        self._lock = threading.Lock()   # one GPU transcription at a time

    def _load(self):
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as e:
                raise TranscribeError("faster-whisper not installed.") from e
            device, compute = _pick_device()
            self._model = WhisperModel(self._model_name, device=device, compute_type=compute,
                                      cpu_threads=self._threads)
        return self._model

    @property
    def denoise(self) -> bool:       # read live: the Settings switch applies to the next utterance
        return self._config.voice.denoise

    def warm(self) -> None:
        """Load the model now (a background thread calls this the moment a recording starts)."""
        self._load()

    def session(self) -> "StreamSession":
        return StreamSession(self)

    # internal — run the model on a float32 array, return [(start, end, text)]
    def _run(self, audio) -> list[tuple[float, float, str]]:
        model = self._load()
        with self._lock:
            segments, _info = model.transcribe(
                audio, language="en", beam_size=1,
                condition_on_previous_text=False, vad_filter=True,   # VAD: no hallucinated words on silence
                initial_prompt=(self._bias() if self._bias else "") or None,
            )
            return [(s.start or 0.0, s.end or 0.0, s.text) for s in segments]


class StreamSession:
    def __init__(self, engine: StreamingWhisper):
        self._engine = engine
        self._buf = bytearray()            # raw PCM16 little-endian
        self._committed_text = ""
        self._committed_samples = 0        # samples consumed into _committed_text
        self._last_run_samples = 0
        self._last_text = ""               # what the last *finished* poll said...
        self._last_text_samples = 0        # ...about everything up to this many samples

    # --- called from the WS handler ---------------------------------------
    def feed(self, pcm16: bytes) -> None:
        self._buf.extend(pcm16)

    @property
    def _total_samples(self) -> int:
        return len(self._buf) // 2

    def audio(self):
        """(raw, heard): the whole recording as float32, and the same after the
        suppression Whisper is given. Memory only; the caller decides how long to keep it."""
        import numpy as np

        raw = np.frombuffer(bytes(self._buf), dtype="<i2").astype("float32") / 32768.0
        heard = denoise(raw) if getattr(self._engine, "denoise", False) else raw
        return raw, heard

    def _tail_array(self):
        import numpy as np

        start = self._committed_samples
        cap = int(_MAX_TAIL_SECONDS * _SR)
        if self._total_samples - start > cap:
            start = self._total_samples - cap
        raw = bytes(self._buf[start * 2:])
        arr = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
        if getattr(self._engine, "denoise", False):
            # the noise floor comes from the whole recording, applied to the tail
            whole = np.frombuffer(bytes(self._buf), dtype="<i2").astype("float32") / 32768.0
            arr = denoise(arr, noise_from=whole)
        return arr, start

    def poll(self) -> str | None:
        """Best full-text estimate, or None if not enough new audio yet."""
        if self._total_samples - self._last_run_samples < _MIN_NEW_SECONDS * _SR:
            return None
        self._last_run_samples = heard = self._total_samples

        arr, tail_start = self._tail_array()
        if arr.size < _SR * 0.3:
            return None
        try:
            segs = self._engine._run(arr)
        except Exception as e:  # noqa: BLE001
            raise TranscribeError(str(e)) from e

        tail_dur = arr.size / _SR
        cutoff = tail_dur - _KEEP_PROVISIONAL_SECONDS
        newly_committed = []
        provisional = []
        for start, end, text in segs:
            (newly_committed if end <= cutoff else provisional).append((end, text))

        if newly_committed:
            self._committed_text = (
                self._committed_text + " " + " ".join(t.strip() for _, t in newly_committed)
            ).strip()
            last_end = newly_committed[-1][0]
            self._committed_samples = tail_start + int(last_end * _SR)

        interim = " ".join(t.strip() for _, t in provisional)
        self._last_text = (self._committed_text + " " + interim).strip()
        self._last_text_samples = heard
        return self._last_text

    def _covered(self) -> bool:
        """True when the last finished poll heard everything that matters: all but
        a sliver of the audio, or the rest is plain silence (the pause before 'end')."""
        import numpy as np

        extra = self._total_samples - self._last_text_samples
        if extra < _COVERED_SECONDS * _SR:
            return True
        rest = np.frombuffer(bytes(self._buf[self._last_text_samples * 2:]), dtype="<i2").astype("float32") / 32768.0
        return float(np.sqrt((rest ** 2).mean())) < _SILENT_RMS

    def finish(self) -> str:
        """The whole text. When a poll already heard (nearly) everything — the
        usual case, the pause before "end" is polled too — that answer is the
        final one and costs nothing; else one pass over the un-committed tail."""
        if self._last_text and self._covered():
            return self._last_text
        arr, _ = self._tail_array()
        if arr.size >= _SR * 0.2:
            try:
                segs = self._engine._run(arr)
                tail_text = " ".join(t.strip() for _, _, t in segs)
                return (self._committed_text + " " + tail_text).strip()
            except Exception:  # noqa: BLE001
                pass
        return self._committed_text.strip()
