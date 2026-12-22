"""The two ONNX model files: where they come from, their checksums, and the
first-enable download. Both are from the OpenCV Zoo, pinned to one commit:

  YuNet  face_detection_yunet_2023mar.onnx   MIT         (Shiqi Yu)
  SFace  face_recognition_sface_2021dec.onnx Apache-2.0  (Zhong et al.)

Each file is verified by SHA-256 before it is moved into place; a plain GET,
no identifiers. See .claude/rules/local-first.md case 12 and
frontend/vendor/faces-LICENSES.txt for the licence texts."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

__all__ = ["FaceModels", "FaceModelError", "REVISION", "MODELS"]

REVISION = "48b10fa505aeb51fbd127fc60a5c660040e823b7"
BASE_URL = f"https://github.com/opencv/opencv_zoo/raw/{REVISION}/models"


class FaceModelError(RuntimeError):
    pass


@dataclass(frozen=True)
class Asset:
    name: str          # local file name
    path: str          # path inside the zoo repo
    sha256: str
    size: int


MODELS = {
    "detector": Asset("face_detection_yunet_2023mar.onnx",
                      "face_detection_yunet/face_detection_yunet_2023mar.onnx",
                      "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4", 232589),
    "recognizer": Asset("face_recognition_sface_2021dec.onnx",
                        "face_recognition_sface/face_recognition_sface_2021dec.onnx",
                        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79", 38696353),
}

Progress = Callable[[int, int], None]


class FaceModels:
    def __init__(self, root: str | Path, *, base_url: str = BASE_URL, assets: dict | None = None):
        self.root = Path(root).expanduser()
        self._url = base_url.rstrip("/")
        self._assets = MODELS if assets is None else assets

    def path(self, which: str) -> Path:
        return self.root / self._assets[which].name

    def _have(self, a: Asset) -> bool:
        p = self.root / a.name
        return p.exists() and p.stat().st_size == a.size

    def ready(self) -> bool:
        return all(self._have(a) for a in self._assets.values())

    def total_bytes(self) -> int:
        return sum(a.size for a in self._assets.values() if not self._have(a))

    def download(self, progress: Progress | None = None) -> None:
        import httpx

        todo = [a for a in self._assets.values() if not self._have(a)]
        total = sum(a.size for a in todo)
        done = 0
        self.root.mkdir(parents=True, exist_ok=True)
        if progress:
            progress(0, total)
        for a in todo:
            dest = self.root / a.name
            part = dest.with_name(dest.name + ".part")
            h = hashlib.sha256()
            try:
                with httpx.stream("GET", f"{self._url}/{a.path}", follow_redirects=True,
                                  headers={"User-Agent": "io-assistant"}, timeout=60) as r:
                    r.raise_for_status()
                    with part.open("wb") as f:
                        for chunk in r.iter_bytes(1 << 18):
                            f.write(chunk)
                            h.update(chunk)
                            done += len(chunk)
                            if progress:
                                progress(done, total)
                if h.hexdigest() != a.sha256:
                    raise FaceModelError(f"Face model download failed its checksum check: {a.name}")
                part.replace(dest)
            except httpx.HTTPError as e:
                raise FaceModelError(f"Face model download failed ({a.name}): {e}") from e
            finally:
                part.unlink(missing_ok=True)
        if progress:
            progress(total, total)
