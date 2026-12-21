"""Kokoro-82M (Apache-2.0) via ONNX Runtime on the CPU.

CPU only on purpose: the GPU is the chat model's (resource-budget.md), and at
~0.35× real time on a laptop CPU Kokoro doesn't need it. Threads are capped
like the local backend's so the machine stays usable."""
from __future__ import annotations

import os

import numpy as np

from io_assistant.config import VoiceConfig
from io_assistant.speak.interface import SpeakError
from io_assistant.speak.kokoro_assets import KokoroAssets

__all__ = ["KokoroEngine", "blend_styles"]


def blend_styles(a: np.ndarray, b: np.ndarray | None, mix: float) -> np.ndarray:
    """Voices are style vectors: a blend is a linear mix of two of them."""
    if b is None or mix <= 0.0:
        return a
    return ((1.0 - mix) * a + mix * b).astype(np.float32)


def _threads() -> int:
    return max(1, (os.cpu_count() or 4) // 2 - 1)


class KokoroEngine:
    name = "kokoro"

    def __init__(self, cfg: VoiceConfig, cache: dict | None = None):
        self._cfg = cfg
        self._assets = KokoroAssets(cfg.kokoro_dir)
        self._cache = cache if cache is not None else {}

    def prepare(self) -> None:
        if not self._assets.ready(self._cfg.kokoro_model):
            raise SpeakError("Kokoro isn't downloaded yet")

    def _model(self):
        key = self._cfg.kokoro_model
        if key not in self._cache:
            try:
                import onnxruntime as rt
                from kokoro_onnx import Kokoro
            except ImportError as e:
                raise SpeakError(f"Kokoro needs the kokoro-onnx package: {e}") from e
            so = rt.SessionOptions()
            so.intra_op_num_threads = _threads()
            session = rt.InferenceSession(str(self._assets.model_path(key)), sess_options=so,
                                          providers=["CPUExecutionProvider"])
            self._cache[key] = Kokoro.from_session(session, str(self._assets.voices_npz()))
        return self._cache[key]

    def _style(self) -> np.ndarray:
        c = self._cfg
        a = self._assets.voice_style(c.kokoro_voice)
        b = self._assets.voice_style(c.kokoro_voice_b) if c.kokoro_voice_b else None
        return blend_styles(a, b, c.kokoro_mix)

    def render(self, sentence: str, *, speed: float) -> tuple[np.ndarray, int]:
        lang = "en-gb" if self._cfg.kokoro_voice.startswith("b") else "en-us"
        try:
            x, rate = self._model().create(sentence, voice=self._style(), speed=speed, lang=lang)
        except SpeakError:
            raise
        except Exception as e:  # noqa: BLE001
            raise SpeakError(f"Kokoro failed: {e}") from e
        return np.asarray(x, dtype=np.float32), rate
