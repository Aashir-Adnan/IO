"""Audio features for the wake word: log-mel spectrogram -> 96-d speech embedding.

The two ONNX models are openWakeWord's frozen feature models (Apache-2.0,
vendored in ``models/``). This is a small re-implementation of its feature
pipeline on plain numpy + onnxruntime, one thread each, so IO needs no extra
dependency and the always-on cost stays tiny.

Timing: one embedding per 1280 samples (80 ms) of 16 kHz audio. An embedding
looks at the 76 mel frames (about 0.76 s) ending at its position, so it lags
the audio by ``EMBED_LAG`` samples; the classifier head reads 16 of them
(~1.3 s). Local only, no network, nothing here touches disk but the model files.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

__all__ = ["FeatureStream", "embed_clip", "FRAME", "WINDOW", "EMBED_LAG", "EMBED_DIM"]

FRAME = 1280          # samples per embedding step (80 ms at 16 kHz)
WINDOW = 16           # embeddings the head reads
EMBED_DIM = 96
EMBED_LAG = 12400     # samples between an embedding's position and the audio it ends at
_MEL_BINS = 32
_MEL_FRAMES = 76
_MODELS = Path(__file__).resolve().parent / "models"

_sessions: dict = {}
_silence: list = []


def _session(name: str):
    """One single-threaded CPU session per model, shared by all streams."""
    if name not in _sessions:
        import onnxruntime as ort

        so = ort.SessionOptions()
        so.intra_op_num_threads = 1
        so.inter_op_num_threads = 1
        so.log_severity_level = 3
        so.add_session_config_entry("session.intra_op.allow_spinning", "0")
        _sessions[name] = ort.InferenceSession(
            str(_MODELS / name), sess_options=so, providers=["CPUExecutionProvider"])
    return _sessions[name]


def _mel(samples: np.ndarray) -> np.ndarray:
    """int16 samples (n,) -> (frames, 32) mel features."""
    x = samples.astype(np.float32)[None, :]
    out = _session("melspectrogram.onnx").run(None, {"input": x})[0]
    return np.squeeze(out).astype(np.float32) / 10.0 + 2.0


def _embed(mel_window: np.ndarray) -> np.ndarray:
    """(76, 32) -> (96,)"""
    x = mel_window[None, :, :, None].astype(np.float32)
    return _session("embedding_model.onnx").run(None, {"input_1": x})[0].reshape(-1)


def embed_clip(samples: np.ndarray) -> np.ndarray:
    """Embeddings of a whole clip at once -> (T, 96). Used by the offline
    trainer and tests; the live path is FeatureStream."""
    mel = _mel(samples)
    n = (len(mel) - _MEL_FRAMES) // 8 + 1
    if n <= 0:
        return np.zeros((0, EMBED_DIM), np.float32)
    return np.stack([_embed(mel[i * 8:i * 8 + _MEL_FRAMES]) for i in range(n)])


def _silence_embedding() -> np.ndarray:
    if not _silence:
        e = embed_clip(np.zeros(FRAME * 12, np.int16))
        _silence.append(e[-1] if len(e) else np.zeros(EMBED_DIM, np.float32))
    return _silence[0]


class FeatureStream:
    """Feed 1280-sample int16 frames; get one new embedding per frame."""

    def __init__(self):
        self._raw = np.zeros(0, np.int16)
        self._mel = np.ones((_MEL_FRAMES, _MEL_BINS), np.float32)
        self.embeddings = np.tile(_silence_embedding(), (WINDOW, 1))

    def feed(self, frame: np.ndarray) -> np.ndarray:
        """``frame``: exactly FRAME int16 samples -> the new (96,) embedding."""
        if len(frame) != FRAME:
            raise ValueError(f"feed exactly {FRAME} samples, got {len(frame)}")
        self._raw = np.concatenate([self._raw, frame.astype(np.int16)])[-(FRAME + 480):]
        mel = _mel(self._raw)
        self._mel = np.vstack([self._mel, mel])[-(_MEL_FRAMES * 4):]
        emb = _embed(self._mel[-_MEL_FRAMES:])
        self.embeddings = np.vstack([self.embeddings, emb])[-WINDOW:]
        return emb

    def window(self) -> np.ndarray:
        """The last WINDOW embeddings, flattened for the head -> (1536,)."""
        return self.embeddings.reshape(-1)
