"""The wake-word classifier head: a tiny numpy MLP over 16 speech embeddings.

Weights live in ``models/hey_io.npz`` (arrays w1, b1, w2, b2). Plain numpy so
the head needs no ML runtime; it runs once per 80 ms and costs microseconds.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

__all__ = ["Head", "load_head", "DEFAULT_HEAD"]

DEFAULT_HEAD = Path(__file__).resolve().parent / "models" / "hey_io.npz"


class Head:
    def __init__(self, w1, b1, w2, b2):
        self.w1 = np.asarray(w1, np.float32)
        self.b1 = np.asarray(b1, np.float32)
        self.w2 = np.asarray(w2, np.float32).reshape(-1)
        self.b2 = float(np.asarray(b2).reshape(-1)[0])

    def score(self, window: np.ndarray) -> float:
        """(1536,) -> probability in [0, 1] that the window ends on "Hey IO"."""
        h = np.maximum(window.astype(np.float32) @ self.w1 + self.b1, 0.0)
        z = float(h @ self.w2 + self.b2)
        return 1.0 / (1.0 + np.exp(-max(-30.0, min(30.0, z))))

    def score_many(self, windows: np.ndarray) -> np.ndarray:
        h = np.maximum(windows.astype(np.float32) @ self.w1 + self.b1, 0.0)
        z = np.clip(h @ self.w2 + self.b2, -30, 30)
        return 1.0 / (1.0 + np.exp(-z))

    def save(self, path) -> None:
        np.savez_compressed(path, w1=self.w1, b1=self.b1, w2=self.w2, b2=np.float32(self.b2))


def load_head(path: str | Path | None = None) -> Head:
    d = np.load(path or DEFAULT_HEAD)
    return Head(d["w1"], d["b1"], d["w2"], d["b2"])
