"""The shared speech pipeline: text prep → sentences → engine → gaps → pitch /
volume → WAV. Engines only turn one sentence into samples; everything the
voice studio tunes besides the voice itself happens here, deterministically."""
from __future__ import annotations

import numpy as np

from io_assistant.config import VoiceConfig
from io_assistant.speak import audio
from io_assistant.speak.interface import SpeakError
from io_assistant.speak.speech_text import prep_for_speech, split_sentences

__all__ = ["PipelineSpeaker", "gap_after", "play_wav"]


def gap_after(sentence: str, cfg: VoiceConfig) -> float:
    return cfg.gap_sentence if sentence.rstrip().endswith((".", "?", "!")) else cfg.gap_clause


class PipelineSpeaker:
    """A `Speaker` built from an engine (`render(sentence, speed=) -> (samples, rate)`,
    optional `prepare()` that raises SpeakError when the engine can't run)."""

    def __init__(self, engine, cfg: VoiceConfig):
        self.engine = engine
        self.engine_name = getattr(engine, "name", "engine")
        self._cfg = cfg

    def synthesize(self, text: str) -> bytes:
        prepare = getattr(self.engine, "prepare", None)
        if prepare:
            prepare()
        cfg = self._cfg
        sentences = split_sentences(prep_for_speech(text))
        ratio = audio.pitch_ratio(cfg.pitch)
        # The resample that raises the pitch also shortens the speech; ask the
        # engine for the opposite so the pace stays what `speed` says.
        engine_speed = min(2.5, max(0.4, cfg.speed / ratio))
        chunks, rate = [], 22050
        for s in sentences:
            x, rate = self.engine.render(s, speed=engine_speed)
            chunks.append(x)
        gaps = [gap_after(s, cfg) for s in sentences[:-1]]
        x = audio.assemble(chunks, rate, gaps)
        return audio.to_wav(audio.apply_volume(x, cfg.volume), rate, pitch_ratio=ratio)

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
    except Exception as e:  # pragma: no cover - needs an output device
        raise SpeakError(f"playback failed: {e}") from e
