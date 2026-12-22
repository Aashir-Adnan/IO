"""Kokoro-82M (Apache-2.0) via ONNX Runtime on the CPU.

CPU only on purpose: the GPU is the chat model's (resource-budget.md), and at
~0.4× real time (fp32) on a laptop CPU Kokoro doesn't need it. Threads are capped
like the local backend's so the machine stays usable."""
from __future__ import annotations

import os

import numpy as np

from io_assistant.config import VoiceConfig
from io_assistant.speak.interface import SpeakError
from io_assistant.speak.kokoro_assets import KokoroAssets

__all__ = ["KokoroEngine"]


def _threads() -> int:
    return max(1, (os.cpu_count() or 4) // 2 - 1)


class KokoroEngine:
    name = "kokoro"

    def __init__(self, cfg: VoiceConfig, cache: dict | None = None):
        self._cfg = cfg
        self._assets = KokoroAssets(cfg.kokoro_dir)
        self._cache = cache if cache is not None else {}

    def prepare(self) -> None:
        if not self._assets.ready():
            raise SpeakError("Voice needs a one-time download")

    def _model(self):
        if "model" not in self._cache:
            try:
                import onnxruntime as rt
                from kokoro_onnx import Kokoro
            except ImportError as e:
                raise SpeakError(f"Kokoro needs the kokoro-onnx package: {e}") from e
            so = rt.SessionOptions()
            so.intra_op_num_threads = _threads()
            session = rt.InferenceSession(str(self._assets.model_path()), sess_options=so,
                                          providers=["CPUExecutionProvider"])
            self._cache["model"] = Kokoro.from_session(session, str(self._assets.voices_npz()))
        return self._cache["model"]

    def _create(self, text: str, speed: float) -> tuple[np.ndarray, int]:
        voice = self._cfg.kokoro_voice
        lang = "en-gb" if voice.startswith("b") else "en-us"
        try:
            x, rate = self._model().create(text, voice=self._assets.voice_style(voice), speed=speed, lang=lang)
        except SpeakError:
            raise
        except Exception as e:  # noqa: BLE001
            raise SpeakError(f"Kokoro failed: {e}") from e
        return np.asarray(x, dtype=np.float32), rate

    def render(self, sentence: str, *, speed: float, _depth: int = 0) -> tuple[np.ndarray, int]:
        """Never returns silence for text. Some inputs make the model emit NaN (the
        chunk would be trimmed to nothing and its words silently lost): retry at a
        nudged speed, then speak the chunk in two halves, then raise."""
        rate = 24000
        for sp in (speed, speed * 1.04, speed * 0.96):
            x, rate = self._create(sentence, sp)
            if len(x) and np.isfinite(x).all():
                return x, rate
        words = sentence.split()
        if len(words) >= 2 and _depth < 4:
            mid = len(words) // 2
            a, rate = self.render(" ".join(words[:mid]), speed=speed, _depth=_depth + 1)
            b, _ = self.render(" ".join(words[mid:]), speed=speed, _depth=_depth + 1)
            return np.concatenate([a, np.zeros(int(rate * 0.06), dtype=np.float32), b]), rate
        raise SpeakError(f"Kokoro produced no audio for: {sentence[:60]!r}")
