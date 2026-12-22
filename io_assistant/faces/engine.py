"""Detection + embedding behind one small interface.

`FaceEngine.analyse(path)` is all the rest of IO knows. `OpenCVFaceEngine`
implements it with YuNet (detector) and SFace (recognizer) through
cv2.FaceDetectorYN / cv2.FaceRecognizerSF. Swapping in better weights means
another class with the same method (and a new embedding dimension → migration).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np

from io_assistant.faces.quality import passes

__all__ = ["DetectedFace", "Analysis", "FaceEngine", "OpenCVFaceEngine", "thread_budget"]

CROP_PX = 128


@dataclass
class DetectedFace:
    x: int
    y: int
    w: int
    h: int
    score: float
    sharpness: float
    embedding: np.ndarray            # L2-normalised, float32
    crop: bytes = b""                # small JPEG of the face


@dataclass
class Analysis:
    faces: list[DetectedFace] = field(default_factory=list)
    detected: int = 0                # before the quality filter


class FaceEngine(Protocol):
    dim: int

    def analyse(self, path: Path) -> Analysis: ...


def thread_budget(configured: int = 0) -> int:
    """resource-budget.md: physical cores - 2, at least 1."""
    if configured > 0:
        return configured
    logical = os.cpu_count() or 4
    return max(1, logical // 2 - 2)


def _load(path: Path, max_side: int):
    """BGR array, EXIF-rotated, downscaled so the long side <= max_side.
    Returns (bgr, k) with k = analysed pixels per original pixel."""
    from PIL import Image, ImageOps

    with Image.open(path) as im:
        orig_long = max(im.size)
        im.draft("RGB", (max_side, max_side))           # cheap JPEG downscale
        im = ImageOps.exif_transpose(im).convert("RGB")
        if max(im.size) > max_side:
            f = max_side / max(im.size)
            im = im.resize((max(1, round(im.width * f)), max(1, round(im.height * f))),
                           Image.LANCZOS)
        k = max(im.size) / orig_long
        arr = np.asarray(im)[:, :, ::-1].copy()
    return arr, k


class OpenCVFaceEngine:
    dim = 128

    def __init__(self, detector_path: str | Path, recognizer_path: str | Path, cfg):
        import cv2

        self._cv2 = cv2
        self._cfg = cfg
        cv2.setNumThreads(thread_budget(cfg.threads))
        # low detector threshold: the quality filter makes the final call
        self._det = cv2.FaceDetectorYN.create(
            str(detector_path), "", (320, 320), 0.6, 0.3, 50)
        self._rec = cv2.FaceRecognizerSF.create(str(recognizer_path), "")

    def analyse(self, path: Path) -> Analysis:
        cv2 = self._cv2
        cfg = self._cfg
        img, k = _load(path, cfg.max_side)
        h, w = img.shape[:2]
        self._det.setInputSize((w, h))
        _, rows = self._det.detect(img)
        out = Analysis()
        if rows is None:
            return out
        out.detected = len(rows)
        for r in rows:
            score = float(r[14])
            bx, by, bw, bh = (float(v) for v in r[:4])
            ow_px, oh_px = bw / k, bh / k
            if score < cfg.min_detect_score or min(ow_px, oh_px) < cfg.min_face_px:
                continue                                # skip the costly part early
            aligned = self._rec.alignCrop(img, r)
            sharp = float(cv2.Laplacian(cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY),
                                        cv2.CV_64F).var())
            if not passes(score=score, w=ow_px, h=oh_px, sharpness=sharp, cfg=cfg):
                continue
            feat = self._rec.feature(aligned).reshape(-1).astype(np.float32)
            n = float(np.linalg.norm(feat))
            if n == 0:
                continue
            out.faces.append(DetectedFace(
                x=round(bx / k), y=round(by / k), w=round(ow_px), h=round(oh_px),
                score=score, sharpness=sharp, embedding=feat / n,
                crop=_crop_jpeg(cv2, img, bx, by, bw, bh)))
        return out


def _crop_jpeg(cv2, img, x, y, w, h) -> bytes:
    """A square thumbnail around the face with 30% margin."""
    cx, cy = x + w / 2, y + h / 2
    half = max(w, h) * 0.65
    H, W = img.shape[:2]
    x0, y0 = int(max(0, cx - half)), int(max(0, cy - half))
    x1, y1 = int(min(W, cx + half)), int(min(H, cy + half))
    patch = img[y0:y1, x0:x1]
    if patch.size == 0:
        return b""
    patch = cv2.resize(patch, (CROP_PX, CROP_PX), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", patch, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return buf.tobytes() if ok else b""
