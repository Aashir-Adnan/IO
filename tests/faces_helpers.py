"""Synthetic faces for tests: an "identity" is a random unit vector, a photo of
it is that vector plus noise. No model, no image — the clustering and the
constraints are what's under test."""
from __future__ import annotations

import numpy as np

from io_assistant.db import models as m
from io_assistant.faces.engine import Analysis, DetectedFace

DIM = 128


def identity(seed: int) -> np.ndarray:
    v = np.random.default_rng(seed).normal(size=DIM)
    return v / np.linalg.norm(v)


def sample(ident: np.ndarray, seed: int, noise: float = 0.5) -> np.ndarray:
    v = ident + np.random.default_rng(10_000 + seed).normal(size=DIM) * noise / np.sqrt(DIM)
    return (v / np.linalg.norm(v)).astype(np.float32)


def face(emb, *, x=10, y=10, w=90, h=90, score=0.95, sharp=100.0, crop=b"\xff\xd8fake") -> DetectedFace:
    return DetectedFace(x=x, y=y, w=w, h=h, score=score, sharpness=sharp,
                        embedding=np.asarray(emb, dtype=np.float32), crop=crop)


def node(db, path: str, *, media_kind="image", content_hash="h1") -> m.FileNode:
    n = m.FileNode(path=path, path_key=path, parent_key=path.rsplit("/", 1)[0], kind="file",
                   media_kind=media_kind, content_hash=content_hash, status="ok")
    db.add(n)
    db.flush()
    return n


class FakeEngine:
    """Maps a file name to canned detections."""
    dim = DIM

    def __init__(self, table: dict[str, list[DetectedFace]] | None = None):
        self.table = table or {}
        self.seen: list[str] = []

    def analyse(self, path):
        self.seen.append(str(path))
        fs = self.table.get(str(path), [])
        return Analysis(faces=list(fs), detected=len(fs))
