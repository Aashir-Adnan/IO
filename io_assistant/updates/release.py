"""Updates for installed builds (GitHub Releases), as opposed to the git
checkout updater in check.py.

An install carries `install.json` in its folder. The check is one plain GET of
the release manifest (`latest.json`, made by CI) — no API, no token, no IO
identifiers; see rules/local-first.md case 7. Applying downloads this
platform's installer, verifies its SHA-256, and hands off to it: a running
process can't replace its own venv. Everything here is deterministic Python."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from io_assistant.config import Config
from io_assistant.updates.check import UpdateStatus

INSTALL_FILE = "install.json"


class ReleaseError(Exception):
    pass


# ── versions ────────────────────────────────────────────────────────────────

_VER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.]+))?$")


def parse_version(v: str) -> tuple:
    """Semver-ordered key: a release sorts after its pre-releases, and
    pre-release parts compare numerically where they are numbers (rc10 > rc9)."""
    m = _VER.match(v.strip())
    if not m:
        raise ReleaseError(f"not a version: {v!r}")
    major, minor, patch, pre = m.groups()
    base = (int(major), int(minor), int(patch))
    if pre is None:
        return (*base, 1, ())
    parts = tuple((0, int(p), "") if p.isdigit() else (1, 0, p)
                  for p in re.findall(r"\d+|[A-Za-z]+", pre))
    return (*base, 0, parts)


def is_newer(candidate: str, current: str) -> bool:
    return parse_version(candidate) > parse_version(current)


# ── install marker ──────────────────────────────────────────────────────────

@dataclass(frozen=True)
class InstallInfo:
    kind: str
    version: str
    platform: str
    manifest_url: str = ""


def install_root() -> Path:
    """The folder IO's source lives in (the install folder for a release)."""
    return Path(__file__).resolve().parents[2]


def read_install(root: Path) -> InstallInfo | None:
    try:
        d = json.loads((root / INSTALL_FILE).read_text())
        if d.get("kind") != "release":
            return None
        return InstallInfo(kind="release", version=str(d["version"]),
                           platform=str(d["platform"]),
                           manifest_url=str(d.get("manifest_url", "")))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def platform_key() -> str | None:
    m = platform.machine().lower()
    if sys.platform.startswith("linux") and m in ("x86_64", "amd64"):
        return "linux-x86_64"
    if sys.platform == "win32" and m in ("amd64", "x86_64"):
        return "windows-x64"
    return None


# ── check + download ────────────────────────────────────────────────────────

def _get(url: str, timeout: float):
    import httpx

    # A plain GET of a public file. No cookies, no auth, a generic agent.
    r = httpx.get(url, timeout=timeout, follow_redirects=True,
                  headers={"User-Agent": "io-updater"})
    r.raise_for_status()
    return r


_STABLE_PATH = "/releases/latest/download/"
_CHANNEL_PATH = "/releases/download/prerelease-channel/"


def manifest_url_for(info: InstallInfo, override: str = "") -> str:
    """Where to read the manifest. GitHub's `releases/latest` skips
    pre-releases, so a pre-release install (version has a "-") reads the
    `prerelease-channel` release instead, which CI refreshes on every tag."""
    if override:
        return override
    url = info.manifest_url
    if "-" in info.version:
        return url.replace(_STABLE_PATH, _CHANNEL_PATH)
    return url


def check_release(info: InstallInfo, manifest_url: str = "",
                  timeout: float = 15.0) -> UpdateStatus:
    """Never raises; failures land in `.error`. A 404 means no manifest is
    published yet (e.g. only pre-releases exist): not an error."""
    import httpx

    s = UpdateStatus(kind="release", version=info.version, checked_at=time.time())
    try:
        url = manifest_url_for(info, manifest_url)
        if not url:
            raise ReleaseError("no manifest URL")
        try:
            m = _get(url, timeout).json()
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                return s
            raise
        s.latest = str(m["version"])
        s.notes_url = str(m.get("notes_url", ""))
        if not is_newer(s.latest, info.version):
            return s
        asset = (m.get("assets") or {}).get(info.platform)
        if not asset:
            s.error = f"IO {s.latest} is out, but there is no download for {info.platform}"
            return s
        s.asset = {k: asset[k] for k in ("name", "url", "sha256", "size") if k in asset}
        s.available = True
        s.behind = 1
        s.subjects = [f"IO {s.latest}"]
    except Exception as e:  # noqa: BLE001 — offline, bad JSON, HTTP errors
        s.error = str(e) or type(e).__name__
        s.available = False
    return s


def download_asset(asset: dict, dest: Path, timeout: float = 300.0) -> Path:
    """Download to `dest/<name>` and verify the manifest's SHA-256. A mismatch
    deletes the file and raises."""
    import httpx

    name = Path(asset["name"]).name   # never a path from the manifest
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / name
    tmp = out.with_suffix(out.suffix + ".part")
    h = hashlib.sha256()
    try:
        with httpx.stream("GET", asset["url"], timeout=timeout, follow_redirects=True,
                          headers={"User-Agent": "io-updater"}) as r:
            r.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in r.iter_bytes(1 << 16):
                    h.update(chunk)
                    f.write(chunk)
        if h.hexdigest() != str(asset["sha256"]).lower():
            raise ReleaseError(f"checksum mismatch for {name}; the download was discarded")
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
    if out.suffix in ("", ".run", ".sh"):
        out.chmod(0o755)
    return out


def update_command(installer: Path, root: Path, plat: str, pid: int) -> list[str]:
    """The detached command that applies `installer` once IO (pid) has exited."""
    if plat == "windows-x64":
        ps = (f"Wait-Process -Id {pid} -Timeout 60 -ErrorAction SilentlyContinue; "
              f"& '{installer}' /SILENT /SUPPRESSMSGBOXES /NORESTART /RELAUNCH "
              f"'/DIR={root}'")
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps]
    return ["sh", installer.as_posix(), "--update", "--yes",
            "--prefix", root.as_posix(), "--wait-pid", str(pid)]


def data_dir() -> Path:
    return Path(os.path.expanduser("~/.local/share/io"))


def apply_release(updater: "ReleaseUpdater") -> None:
    """Download + verify this platform's installer, then start it detached.
    The caller exits the service right after."""
    st = updater.status
    if not st.available or not st.asset:
        raise ReleaseError("IO is already up to date.")
    import httpx

    try:
        path = download_asset(st.asset, data_dir() / "updates")
    except httpx.HTTPError as e:
        raise ReleaseError(f"couldn't download {st.asset.get('name')}: {e}") from e
    cmd = update_command(path, updater.repo, updater.info.platform, os.getpid())
    log = (data_dir() / "update.log").open("ab")
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log, "close_fds": True}
    if os.name == "nt":
        kw["creationflags"] = (subprocess.DETACHED_PROCESS
                               | subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        kw["start_new_session"] = True
    subprocess.Popen(cmd, **kw)


class ReleaseUpdater:
    """UpdateChecker's counterpart for installs. `repo` is the install folder
    (the service's "is there something to update" check)."""

    kind = "release"

    def __init__(self, config: Config, info: InstallInfo, root: Path):
        self._cfg = config.updates
        self.info = info
        self.repo: Path | None = root
        self.status = UpdateStatus(kind="release", version=info.version)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def check_now(self) -> UpdateStatus:
        self.status = check_release(self.info, self._cfg.manifest_url)
        return self.status

    def start(self) -> None:
        if self._thread is not None or not self._cfg.enabled:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _run(self) -> None:
        if self._stop.wait(15.0):
            return
        while not self._stop.is_set():
            self.check_now()
            self._stop.wait(max(60.0, self._cfg.interval_h * 3600.0))


def make_updater(config: Config, root: Path | None = None):
    """ReleaseUpdater for an installed build, else the git UpdateChecker."""
    from io_assistant.updates.apply import UpdateChecker

    root = root or install_root()
    info = read_install(root)
    if info is not None:
        return ReleaseUpdater(config, info, root)
    return UpdateChecker(config)
