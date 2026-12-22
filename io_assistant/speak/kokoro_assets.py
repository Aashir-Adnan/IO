"""Kokoro model files: where they come from, their checksums, and the
first-use download. Pinned to one Hugging Face commit of
onnx-community/Kokoro-82M-v1.0-ONNX (Apache-2.0); every file is verified by
SHA-256 before it is moved into place. Nothing about the user is sent.
See .claude/rules/local-first.md case 12."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from io_assistant.speak.interface import SpeakError
from io_assistant.speak.studio import VOICE_IDS

__all__ = ["KokoroAssets", "Asset", "REVISION", "MODEL_FILE", "VOICE_HASHES"]

REPO = "onnx-community/Kokoro-82M-v1.0-ONNX"
REVISION = "1939ad2a8e416c0acfeecc08a694d14ef25f2231"
BASE_URL = f"https://huggingface.co/{REPO}/resolve/{REVISION}"


@dataclass(frozen=True)
class Asset:
    path: str          # path inside the repo
    sha256: str
    size: int


MODEL_FILE = "onnx/model.onnx"             # fp32, the one shipped variant (see below)
_VOICE_BYTES = 510 * 256 * 4

# Only IO's four voices (speak/studio.py) are downloaded: ~2 MB instead of the
# ~14.6 MB the full English set would take.
VOICE_HASHES = {
    "af_heart": "d583ccff3cdca2f7fae535cb998ac07e9fcb90f09737b9a41fa2734ec44a8f0b",
    "bf_emma": "669fe0647f9dd04fcab92f1439a40eeb4c8b4ab1f82e4996fe3d918ce4a63b73",
    "am_michael": "1d1f21dd8da39c30705cd4c75d039d265e9bc4a2a93ed09bc9e1b1225eb95ba1",
    "am_fenrir": "c27989f741f7ee34d273a39d8a595cc0837d35f5ced9a29b7cc162614616df43",
}

# Why fp32 (325 MB) and not the 163 MB fp16 or 92 MB int8 variants — measured on the dev CPU over
# 120 sentences (4 voices x speeds 0.7/1.0/1.5): fp16 emitted NaN/empty audio for 15.8% of them
# (a whole sentence silently vanished), int8 had none but ran at ~1.2x real time (unusable),
# fp32 had none and ran at ~0.38x. fp16 has no native CPU support, so it is also not faster.
_MODEL = Asset(MODEL_FILE, "8fbea51ea711f2af382e88c833d9e288c6dc82ce5e98421ea61c058ce21a34cb", 325532232)
_DEFAULT_FILES = {MODEL_FILE: _MODEL, **{f"voices/{v}.bin": Asset(f"voices/{v}.bin", h, _VOICE_BYTES)
                                         for v, h in VOICE_HASHES.items()}}

Progress = Callable[[int, int, str], None]


class KokoroAssets:
    def __init__(self, root: str | Path, *, base_url: str = BASE_URL, files: dict | None = None,
                 model_file: str = MODEL_FILE, voices: tuple[str, ...] | None = None):
        self.root = Path(root).expanduser()
        self._url = base_url.rstrip("/")
        self._files = _DEFAULT_FILES if files is None else files
        self._model = model_file
        self._voices = VOICE_IDS if voices is None else voices

    # -- layout -------------------------------------------------------------
    def model_path(self) -> Path:
        return self.root / Path(self._model).name

    def voice_path(self, voice: str) -> Path:
        return self.root / "voices" / f"{voice}.bin"

    def _wanted(self) -> list[tuple[Asset, Path]]:
        out = [(self._files[self._model], self.model_path())]
        out += [(self._files[f"voices/{v}.bin"], self.voice_path(v)) for v in self._voices]
        return out

    def _have(self, a: Asset, p: Path) -> bool:
        return p.exists() and p.stat().st_size == a.size

    def ready(self) -> bool:
        return all(self._have(a, p) for a, p in self._wanted())

    def total_bytes(self) -> int:
        return sum(a.size for a, _ in self._wanted())

    def missing_bytes(self) -> int:
        return sum(a.size for a, p in self._wanted() if not self._have(a, p))

    # -- download -----------------------------------------------------------
    def download(self, progress: Progress) -> None:
        import httpx

        todo = [(a, p) for a, p in self._wanted() if not self._have(a, p)]
        total = sum(a.size for a, _ in todo)
        done = 0
        progress(0, total, "")
        for a, dest in todo:
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_name(dest.name + ".part")
            h = hashlib.sha256()
            try:
                # A plain GET: no cookies, no token, no identifiers. HF redirects
                # to its CDN, so redirects are followed.
                with httpx.stream("GET", f"{self._url}/{a.path}", follow_redirects=True,
                                  headers={"User-Agent": "io-assistant"}, timeout=60) as r:
                    r.raise_for_status()
                    with part.open("wb") as f:
                        for chunk in r.iter_bytes(1 << 20):
                            f.write(chunk)
                            h.update(chunk)
                            done += len(chunk)
                            progress(done, total, dest.name)
                if h.hexdigest() != a.sha256:
                    raise SpeakError(f"Kokoro download failed its checksum check: {dest.name}")
                part.replace(dest)
            except httpx.HTTPError as e:
                raise SpeakError(f"Kokoro download failed ({dest.name}): {e}") from e
            finally:
                part.unlink(missing_ok=True)
        progress(total, total, "")

    # -- voices -------------------------------------------------------------
    def voice_style(self, voice: str) -> np.ndarray:
        return np.fromfile(self.voice_path(voice), dtype=np.float32).reshape(-1, 1, 256)

    def voices_npz(self) -> Path:
        """kokoro-onnx wants a voices archive; build it from the verified bins."""
        out = self.root / "voices.npz"
        have = {v: self.voice_style(v) for v in self._voices if self.voice_path(v).exists()}
        if not out.exists() or len(np.load(out).files) != len(have):
            np.savez(out, **have)
        return out
