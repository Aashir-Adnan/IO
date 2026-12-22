"""Quality filters: a junk face (tiny, unsure, blurred) never reaches a cluster."""
from __future__ import annotations

__all__ = ["passes"]


def passes(*, score: float, w: float, h: float, sharpness: float, cfg) -> bool:
    return (score >= cfg.min_detect_score
            and min(w, h) >= cfg.min_face_px
            and sharpness >= cfg.min_sharpness)
