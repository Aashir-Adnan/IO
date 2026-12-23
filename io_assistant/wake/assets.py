"""The confirm model for the wake word: faster-whisper tiny.en (MIT, Systran
conversion of OpenAI Whisper), downloaded once to ``[wake].models_dir``.

Pinned to one HuggingFace revision, every file SHA-256-checked before it is
moved into place; a plain GET, no identifiers. See
.claude/rules/local-first.md case 14."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

__all__ = ["ConfirmModel", "ConfirmModelError", "REVISION", "FILES"]

REVISION = "0d3d19a32d3338f10357c0889762bd8d64bbdeba"
BASE_URL = f"https://huggingface.co/Systran/faster-whisper-tiny.en/resolve/{REVISION}"


class ConfirmModelError(RuntimeError):
    pass


@dataclass(frozen=True)
class Asset:
    name: str
    sha256: str
    size: int


FILES = (
    Asset("config.json", "14b1b421a90349bc551b881461426b561a874049cb9e4c4864f2ca384f6a7cc5", 2317),
    Asset("tokenizer.json", "929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df", 2128466),
    Asset("vocabulary.txt", "ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf", 422309),
    Asset("model.bin", "1a5afae06a4db91c975c9a9d78be5cc110ee4ea022ad57d55492e4550e936b2a", 75537502),
)
Progress = Callable[[int, int], None]


class ConfirmModel:
    def __init__(self, root: str | Path, *, base_url: str = BASE_URL, files=FILES):
        self.dir = Path(root).expanduser() / "faster-whisper-tiny.en"
        self._url = base_url.rstrip("/")
        self._files = tuple(files)

    def _have(self, a: Asset) -> bool:
        p = self.dir / a.name
        return p.exists() and p.stat().st_size == a.size

    def ready(self) -> bool:
        return all(self._have(a) for a in self._files)

    def total_bytes(self) -> int:
        return sum(a.size for a in self._files if not self._have(a))

    def download(self, progress: Progress | None = None) -> None:
        import httpx

        todo = [a for a in self._files if not self._have(a)]
        total = sum(a.size for a in todo)
        done = 0
        self.dir.mkdir(parents=True, exist_ok=True)
        if progress:
            progress(0, total)
        for a in todo:
            dest = self.dir / a.name
            part = dest.with_name(dest.name + ".part")
            h = hashlib.sha256()
            try:
                with httpx.stream("GET", f"{self._url}/{a.name}", follow_redirects=True,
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
                    raise ConfirmModelError(f"Wake-word model download failed its checksum check: {a.name}")
                part.replace(dest)
            except httpx.HTTPError as e:
                raise ConfirmModelError(f"Wake-word model download failed ({a.name}): {e}") from e
            finally:
                part.unlink(missing_ok=True)
        if progress:
            progress(total, total)
