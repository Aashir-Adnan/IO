"""Write latest.json + SHA256SUMS for a release (run by the release workflow).

    python packaging/make_manifest.py <artifacts_dir> <tag> <owner/repo>

latest.json is what installed builds read to find an update
(io_assistant/updates/release.py): per platform, the installer that applies
it, with its SHA-256 and size. Stdlib only."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

# platform key -> filename suffix of the installer that updates it
INSTALLERS = {
    "linux-x86_64": "-linux-x86_64.run",
    "windows-x64": "-windows-x64-setup.exe",
}
ARTIFACT_SUFFIXES = (".run", ".tar.gz", "-setup.exe")


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def artifacts(d: Path) -> list[Path]:
    return sorted(p for p in d.iterdir()
                  if p.is_file() and p.name.startswith("IO-") and p.name.endswith(ARTIFACT_SUFFIXES))


def build_manifest(d: Path, tag: str, repo: str) -> dict:
    base = f"https://github.com/{repo}/releases"
    assets = {}
    for key, suffix in INSTALLERS.items():
        for p in artifacts(d):
            if p.name.endswith(suffix):
                assets[key] = {"name": p.name, "url": f"{base}/download/{tag}/{p.name}",
                               "sha256": _sha256(p), "size": p.stat().st_size}
    return {"version": tag.removeprefix("v"), "tag": tag,
            "notes_url": f"{base}/tag/{tag}", "assets": assets}


def sha256sums(d: Path) -> str:
    return "".join(f"{_sha256(p)}  {p.name}\n" for p in artifacts(d))


def main(argv: list[str]) -> None:
    d, tag, repo = Path(argv[0]), argv[1], argv[2]
    (d / "latest.json").write_text(json.dumps(build_manifest(d, tag, repo), indent=2) + "\n")
    (d / "SHA256SUMS").write_text(sha256sums(d))
    print((d / "latest.json").read_text())


if __name__ == "__main__":
    main(sys.argv[1:])
