"""Opt-in smoke test with the real YuNet + SFace models on real photos.

    IO_FACE_SMOKE_DIR=<folder of person subfolders, e.g. LFW> uv run pytest tests/test_faces_real_models.py

Models are taken from IO_FACE_MODELS_DIR if set, else downloaded (pinned,
SHA-256-checked) into a temp dir. Never run on a personal photo folder in CI —
the images are the caller's choice; none are committed to the repo."""
import os
from pathlib import Path

import numpy as np
import pytest

SMOKE = os.environ.get("IO_FACE_SMOKE_DIR")
pytestmark = pytest.mark.skipif(not SMOKE, reason="IO_FACE_SMOKE_DIR not set (real-model smoke test)")


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    from io_assistant.config import FacesConfig
    from io_assistant.faces.assets import FaceModels
    from io_assistant.faces.engine import OpenCVFaceEngine
    fm = FaceModels(os.environ.get("IO_FACE_MODELS_DIR") or tmp_path_factory.mktemp("models"))
    if not fm.ready():
        fm.download()
    return OpenCVFaceEngine(fm.path("detector"), fm.path("recognizer"), FacesConfig())


def _people(root: Path, per=8):
    out = {}
    for d in sorted(p for p in Path(root).iterdir() if p.is_dir()):
        imgs = sorted(f for f in d.iterdir() if f.suffix.lower() in (".jpg", ".jpeg", ".png"))
        if len(imgs) >= per:
            out[d.name] = imgs[:per]
        if len(out) == 3:
            break
    return out


def test_detects_embeds_and_separates_people(engine):
    people = _people(SMOKE)
    assert len(people) == 3, "need 3 person folders with ≥8 images each"
    embs, labels = [], []
    for name, imgs in people.items():
        for f in imgs:
            a = engine.analyse(f)
            if not a.faces:        # the quality filter may drop a small/blurred one
                continue
            best = max(a.faces, key=lambda x: x.w * x.h)
            assert best.embedding.shape == (128,) and abs(np.linalg.norm(best.embedding) - 1) < 1e-4
            assert best.crop[:2] == b"\xff\xd8"
            embs.append(best.embedding); labels.append(name)
    assert all(labels.count(n) >= 4 for n in people), "most photos of each person should yield a face"
    E, L = np.array(embs), np.array(labels)
    S = E @ E.T
    same = S[(L[:, None] == L[None, :]) & ~np.eye(len(L), dtype=bool)]
    diff = S[L[:, None] != L[None, :]]
    assert same.mean() > diff.mean() + 0.3
