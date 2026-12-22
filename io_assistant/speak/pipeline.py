"""The speech pipeline: text prep → sentences → engine → gaps → volume → WAV.

The engine only turns one chunk of text into samples; everything else happens
here, deterministically. Two guarantees, both tested:

* **Nothing is dropped.** `plan()` splits the prepared text into chunks whose
  words, joined back together, are exactly the words of the input. There is no
  length cap anywhere in this module; very long input just takes longer.
* **First sentence first.** `stream()` yields one WAV per chunk as it is made, so
  playback can begin after the first sentence while the rest is synthesised
  (Kokoro runs at ~0.4× real time, so playback stays ahead of synthesis)."""
from __future__ import annotations

import re
from typing import Iterator

import numpy as np

from io_assistant.config import VoiceConfig
from io_assistant.speak import audio
from io_assistant.speak.interface import SpeakError
from io_assistant.speak.speech_text import prep_for_speech, split_sentences

__all__ = ["PipelineSpeaker", "GAP_SENTENCE", "GAP_CLAUSE", "play_wav"]

GAP_SENTENCE = 0.18    # seconds of silence after . ? !
GAP_CLAUSE = 0.12      # after , ; :
_MAX_CHUNK = 300       # chars; Kokoro's window is 510 phonemes, comfortably above this
_MIN_CHUNK = 20        # shorter pieces are joined to a neighbour (the model is weak on tiny inputs)


def _gap_after(chunk: str) -> float:
    return GAP_SENTENCE if chunk.rstrip().endswith((".", "?", "!")) else GAP_CLAUSE


def _wrap(piece: str) -> list[str]:
    """Break an over-long run of words at word boundaries (never mid-word)."""
    if len(piece) <= _MAX_CHUNK:
        return [piece]
    out, cur = [], ""
    for w in piece.split():
        if cur and len(cur) + 1 + len(w) > _MAX_CHUNK:
            out.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    return out + ([cur] if cur else [])


def plan(text: str) -> list[str]:
    """The chunks the engine will be asked to say, in order."""
    pieces: list[str] = []
    for s in split_sentences(prep_for_speech(text)):
        if not re.search(r"[A-Za-z0-9]", s):      # a stray "." says nothing
            continue
        pieces += _wrap(s)
    chunks: list[str] = []
    carry = ""
    for p in pieces:
        p = f"{carry} {p}".strip() if carry else p
        carry = ""
        if len(p) < _MIN_CHUNK:
            carry = p
        else:
            chunks.append(p)
    if carry:
        if chunks and len(chunks[-1]) + 1 + len(carry) <= _MAX_CHUNK:
            chunks[-1] = f"{chunks[-1]} {carry}"
        else:
            chunks.append(carry)
    return chunks


class PipelineSpeaker:
    """A `Speaker` built from an engine (`render(chunk, speed=) -> (samples, rate)`,
    optional `prepare()` that raises SpeakError when the engine can't run)."""

    def __init__(self, engine, cfg: VoiceConfig):
        self.engine = engine
        self.engine_name = getattr(engine, "name", "engine")
        self._cfg = cfg

    def plan(self, text: str) -> list[str]:
        return plan(text)

    def _prepare(self) -> None:
        prepare = getattr(self.engine, "prepare", None)
        if prepare:
            prepare()

    def _samples(self, chunks: list[str]) -> Iterator[tuple[np.ndarray, int]]:
        for i, c in enumerate(chunks):
            x, rate = self.engine.render(c, speed=self._cfg.speed)
            if len(x) == 0:               # words were asked for, so silence is a failure, not an answer
                raise SpeakError(f"no audio was produced for: {c[:60]!r}")
            gap = np.zeros(int(rate * _gap_after(c)), dtype=np.float32) if i < len(chunks) - 1 else np.zeros(0, np.float32)
            yield audio.apply_volume(np.concatenate([np.asarray(x, dtype=np.float32), gap]), self._cfg.volume), rate

    def stream(self, text: str) -> Iterator[bytes]:
        """One WAV per chunk, each ending in its pause; joined they equal synthesize()."""
        self._prepare()
        chunks = plan(text)
        if not chunks:
            yield audio.to_wav(audio.assemble([], 24000, []), 24000)
            return
        for x, rate in self._samples(chunks):
            yield audio.to_wav(x, rate)

    def synthesize(self, text: str) -> bytes:
        self._prepare()
        chunks = plan(text)
        if not chunks:
            return audio.to_wav(audio.assemble([], 24000, []), 24000)
        parts, rate = [], 24000
        for x, rate in self._samples(chunks):
            parts.append(x)
        return audio.to_wav(np.concatenate(parts), rate)

    def say(self, text: str) -> None:
        play_wav(self.synthesize(text))


def play_wav(data: bytes) -> None:
    try:
        import sounddevice as sd
    except ImportError as e:  # pragma: no cover
        raise SpeakError(f"audio playback unavailable: {e}") from e
    x, rate = audio.from_wav(data)
    try:
        sd.play(x.astype(np.float32), rate)
        sd.wait()
    except Exception as e:  # noqa: BLE001  # pragma: no cover - needs an output device
        raise SpeakError(f"playback failed: {e}") from e
