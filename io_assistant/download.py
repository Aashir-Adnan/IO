"""One verified file download: stream a plain GET to `<dest>.part`, check the
SHA-256, then move it into place. Nothing about the user is sent."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Callable


class ChecksumError(Exception):
    pass


def download_verified(url: str, dest: Path, sha256: str, *, on_chunk: Callable[[int], None] | None = None,
                      user_agent: str = "io-assistant", timeout: float = 60, chunk: int = 1 << 18) -> None:
    """httpx errors propagate; a wrong checksum raises ChecksumError. The partial file never survives."""
    import httpx

    part = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    try:
        with httpx.stream("GET", url, follow_redirects=True, headers={"User-Agent": user_agent},
                          timeout=timeout) as r:
            r.raise_for_status()
            with part.open("wb") as f:
                for b in r.iter_bytes(chunk):
                    f.write(b)
                    h.update(b)
                    if on_chunk:
                        on_chunk(len(b))
        if h.hexdigest() != sha256.lower():
            raise ChecksumError(dest.name)
        part.replace(dest)
    finally:
        part.unlink(missing_ok=True)
