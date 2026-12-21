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
from io_assistant.speak.studio import KOKORO_VOICES

__all__ = ["KokoroAssets", "Asset", "REVISION", "MODEL_FILES", "VOICE_HASHES"]

REPO = "onnx-community/Kokoro-82M-v1.0-ONNX"
REVISION = "1939ad2a8e416c0acfeecc08a694d14ef25f2231"
BASE_URL = f"https://huggingface.co/{REPO}/resolve/{REVISION}"


@dataclass(frozen=True)
class Asset:
    path: str          # path inside the repo
    sha256: str
    size: int


MODEL_FILES = {"fp16": "onnx/model_fp16.onnx", "int8": "onnx/model_quantized.onnx"}
_VOICE_BYTES = 510 * 256 * 4

VOICE_HASHES = {
    "af_alloy": "c4a6b876047fd7fb472edf4ebd63cfac7c3b958a7cae7c106e8f038ca6308c45",
    "af_aoede": "4a004c33430762e2461eedb2013fad808ef4ab3121f5300f554476caf58d8361",
    "af_bella": "f69d836209b78eb8c66e75e3cda491e26ea838a3674257e9d4e5703cbaf55c8b",
    "af_heart": "d583ccff3cdca2f7fae535cb998ac07e9fcb90f09737b9a41fa2734ec44a8f0b",
    "af_jessica": "a240a5e3c15b43563d6e923bdca8ef5613a23471d9b77653694012435df23bd8",
    "af_kore": "9be5221b6a941c04b561959b8ff0b06e809444dcc4ab7e75a7b23606f691819e",
    "af_nicole": "cd2191ab31b914ed7b318416b0e4440fdf392ddad9106a060819aa600a64f59a",
    "af_nova": "18778272caa0d0eebaea251c35fd635f038434f9eee5e691d02a174bd328414f",
    "af_river": "00a2bcf82b1d86e8f19902ede58c65ccf6c0e43b44b7d74fad54e5d8933c9c30",
    "af_sarah": "4409fbc125afabacc615d94db5398d847006a737b0247d6892b7a9a0007a2f0a",
    "af_sky": "4435255c9744f3f31659e0d714ab7689bf65d9e77ec1cce060f083912614f0b9",
    "am_adam": "162b035ed91cfc48b6046982184c645f72edcdd1b82843347f605d7bf7b15716",
    "am_echo": "3968b92c3c4cd1c4416dbded36c13eaa388a90d5788d02a13e4d781f5f8cf3c3",
    "am_eric": "e8b5be17edd1e3636901ce7598baafe2dc8dd8ff707a0c23bf9e461add7e2832",
    "am_fenrir": "c27989f741f7ee34d273a39d8a595cc0837d35f5ced9a29b7cc162614616df43",
    "am_liam": "52403be32fd047c6a44517cb0bcd6b134f2a18baa73e70ef41651e0eab921ade",
    "am_michael": "1d1f21dd8da39c30705cd4c75d039d265e9bc4a2a93ed09bc9e1b1225eb95ba1",
    "am_onyx": "da5d135b424164916d75a68ffb4c2abce3d7d5ccc82dd1ee6cf447ce286145e6",
    "am_puck": "fcf73c989033e9233e0b98713eca600c8c74dcc1614b37009d5450ff4a2274a0",
    "am_santa": "61150cf726ab6c5ed7a99f90a304f91f5a72c00c592e89ec94e5df11c319227a",
    "bf_alice": "08afa6ba24da61ea5e8efa139e5aadc938d83f0a6da5a900adaf763ac1da5573",
    "bf_emma": "669fe0647f9dd04fcab92f1439a40eeb4c8b4ab1f82e4996fe3d918ce4a63b73",
    "bf_isabella": "3754352c4aaa46d17f27654ab7518d65b62ad6163a0f55a5f4330c2da2c4e94f",
    "bf_lily": "5e0ee32ebe64a467124976b14e69590746f1c4ce41a12b587a50c862edfea335",
    "bm_daniel": "6b3194bbceffb746733cbc22c8f593dd44e401a71d53895a2dca891bc595a1e8",
    "bm_fable": "f889083196807b4adb15e9204252165f503b8d33d3982e681c52443c49d798f1",
    "bm_george": "c4b235a4c1f2cd3b939fed08b899ce9385638b763f7b73a59616c4fc9bd6c9bc",
    "bm_lewis": "b8f671cef828c30e66fdf0b0756a76bba58f6bb3398cbbf27058642acbcedb97",
}

_MODELS = {
    "onnx/model_fp16.onnx": Asset("onnx/model_fp16.onnx",
                                  "ba4527a874b42b21e35f468c10d326fdff3c7fc8cac1f85e9eb6c0dfc35c334a", 163234740),
    "onnx/model_quantized.onnx": Asset("onnx/model_quantized.onnx",
                                       "fbae9257e1e05ffc727e951ef9b9c98418e6d79f1c9b6b13bd59f5c9028a1478", 92361116),
}
_DEFAULT_FILES = {**_MODELS, **{f"voices/{v}.bin": Asset(f"voices/{v}.bin", h, _VOICE_BYTES)
                                for v, h in VOICE_HASHES.items()}}

Progress = Callable[[int, int, str], None]


class KokoroAssets:
    def __init__(self, root: str | Path, *, base_url: str = BASE_URL, files: dict | None = None,
                 model_files: dict | None = None, voices: tuple[str, ...] | None = None):
        self.root = Path(root).expanduser()
        self._url = base_url.rstrip("/")
        self._files = _DEFAULT_FILES if files is None else files
        self._models = MODEL_FILES if model_files is None else model_files
        self._voices = KOKORO_VOICES if voices is None else voices

    # -- layout -------------------------------------------------------------
    def model_path(self, model: str) -> Path:
        return self.root / Path(self._models[model]).name

    def voice_path(self, voice: str) -> Path:
        return self.root / "voices" / f"{voice}.bin"

    def _wanted(self, model: str) -> list[tuple[Asset, Path]]:
        out = [(self._files[self._models[model]], self.model_path(model))]
        out += [(self._files[f"voices/{v}.bin"], self.voice_path(v)) for v in self._voices]
        return out

    def _have(self, a: Asset, p: Path) -> bool:
        return p.exists() and p.stat().st_size == a.size

    def ready(self, model: str) -> bool:
        return all(self._have(a, p) for a, p in self._wanted(model))

    def total_bytes(self, model: str) -> int:
        return sum(a.size for a, _ in self._wanted(model))

    def missing_bytes(self, model: str) -> int:
        return sum(a.size for a, p in self._wanted(model) if not self._have(a, p))

    # -- download -----------------------------------------------------------
    def download(self, model: str, progress: Progress) -> None:
        import httpx

        todo = [(a, p) for a, p in self._wanted(model) if not self._have(a, p)]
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
