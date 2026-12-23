"""A small Drive v3 REST client over httpx: list/search, download, export,
upload (multipart or resumable), folder trees.

Deterministic Python; no model. Every failure is a `DriveError` whose `message`
is short and says what to do. Nothing here knows about chat or the agent.
`api` and the token endpoint are injectable so tests talk to tests/fake_drive.py."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import httpx

from io_assistant import cancel

API = "https://www.googleapis.com"
TOKEN_URI = "https://oauth2.googleapis.com/token"
FOLDER = "application/vnd.google-apps.folder"
_GAPPS = "application/vnd.google-apps."
_FIELDS = "id,name,mimeType,size,modifiedTime,parents,webViewLink,trashed"

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
# Google-native type -> (default export mime, extension)
_EXPORT_DEFAULT = {
    _GAPPS + "document": (DOCX, ".docx"),
    _GAPPS + "spreadsheet": (XLSX, ".xlsx"),
    _GAPPS + "presentation": ("application/pdf", ".pdf"),
    _GAPPS + "drawing": ("application/pdf", ".pdf"),
}
_EXPORT_CHOICES = {      # user word -> (mime, ext)
    "pdf": ("application/pdf", ".pdf"), "docx": (DOCX, ".docx"), "xlsx": (XLSX, ".xlsx"),
    "pptx": (PPTX, ".pptx"), "txt": ("text/plain", ".txt"), "csv": ("text/csv", ".csv"),
    "png": ("image/png", ".png"),
}

MULTIPART_MAX = 5 * 1024 * 1024
CHUNK = 8 * 1024 * 1024               # a multiple of 256 KiB, as Drive requires
DEFAULT_MAX_BYTES = 2 * 1024 ** 3
_SKIP_NAMES = {"__pycache__", "node_modules", ".git", ".venv", "venv"}


class DriveError(Exception):
    """kind: auth | scope | quota | permission | not_found | rate | too_big |
    network | bad_request | server | other. `message` is shown to the user."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind, self.message = kind, message


@dataclass(frozen=True)
class DriveFile:
    id: str
    name: str
    mime: str = ""
    size: int | None = None
    modified: str = ""
    link: str = ""

    @property
    def is_folder(self) -> bool:
        return self.mime == FOLDER

    @property
    def is_google_doc(self) -> bool:
        return self.mime.startswith(_GAPPS) and not self.is_folder


def _file(d: dict) -> DriveFile:
    size = d.get("size")
    return DriveFile(id=d["id"], name=d.get("name", ""), mime=d.get("mimeType", ""),
                     size=int(size) if size not in (None, "") else None,
                     modified=d.get("modifiedTime", ""), link=d.get("webViewLink", ""))


def esc_q(s: str) -> str:
    """Escape a value for a Drive `q` string literal."""
    return s.replace("\\", "\\\\").replace("'", "\\'")


def human(n: int | float) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" or n >= 100 else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def safe_name(name: str) -> str:
    """A remote name made safe as one local file name (no path, no control chars)."""
    n = re.sub(r"[\x00-\x1f]", "", name.replace("\\", "/").split("/")[-1]).strip().strip(".")
    return n or "download"


def unique_name(name: str, taken: Callable[[str], bool]) -> str:
    """`a.txt` -> `a (2).txt` -> `a (3).txt` until `taken(candidate)` is False."""
    if not taken(name):
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    else:
        ext = "." + ext
    i = 2
    while taken(f"{stem} ({i}){ext}"):
        i += 1
    return f"{stem} ({i}){ext}"


# ---- messages ---------------------------------------------------------------
RECONNECT = ("IO's Drive access expired or was revoked. Connect Drive files again in Settings. "
             "(If your Google consent screen is still in \"Testing\", Google ends access every "
             "7 days: set it to \"In production\", see docs/drive-files-setup.md.)")
_REASONS = {
    "storageQuotaExceeded": ("quota", "Your Google Drive is full, so that upload didn't go through."),
    "quotaExceeded": ("quota", "Your Google Drive is full, so that upload didn't go through."),
    "insufficientPermissions": ("scope", "Drive access isn't granted for that. Connect Drive files "
                                         "again in Settings and tick every box on Google's screen."),
    "insufficientScopes": ("scope", "Drive access isn't granted for that. Connect Drive files "
                                    "again in Settings and tick every box on Google's screen."),
    "insufficientFilePermissions": ("permission", "Google says you don't have permission for that file."),
    "forbidden": ("permission", "Google says you don't have permission for that."),
    "appNotAuthorizedToFile": ("permission", "IO can only change files it created in your Drive."),
    "fileNotDownloadable": ("bad_request", "That file can't be downloaded as is."),
    "exportSizeLimitExceeded": ("too_big", "That Google file is over Google's 10 MB export limit."),
    "notFound": ("not_found", "I couldn't find that in your Drive."),
    "rateLimitExceeded": ("rate", "Google is rate-limiting Drive right now. Try again in a minute."),
    "userRateLimitExceeded": ("rate", "Google is rate-limiting Drive right now. Try again in a minute."),
    "dailyLimitExceeded": ("rate", "Google's daily Drive limit for this client is used up. Try tomorrow."),
}
_RETRY_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "backendError"}


def _error_from(resp: httpx.Response) -> DriveError:
    reason, msg = "", ""
    try:
        body = resp.json().get("error", {})
        if isinstance(body, dict):
            msg = body.get("message", "")
            errs = body.get("errors") or []
            reason = (errs[0].get("reason") if errs else "") or body.get("status", "")
    except Exception:  # noqa: BLE001 — non-JSON error body
        pass
    if reason in _REASONS:
        kind, text = _REASONS[reason]
        return DriveError(kind, text)
    code = resp.status_code
    if code == 401:
        return DriveError("auth", RECONNECT)
    if code == 404:
        return DriveError(*_REASONS["notFound"])
    if code == 429:
        return DriveError(*_REASONS["rateLimitExceeded"])
    if code == 403:
        return DriveError("permission", "Google says you don't have permission for that.")
    if code >= 500:
        return DriveError("server", "Google Drive had an error on its side. Try again in a moment.")
    return DriveError("bad_request", f"Drive refused that request ({code}): {msg[:120] or 'bad request'}")


# ---- tokens -------------------------------------------------------------------
class TokenSource:
    """Access tokens from a refresh token (the one in the OS keychain)."""

    def __init__(self, refresh_token: str, client_id: str, client_secret: str, *,
                 token_uri: str = TOKEN_URI, timeout: float = 20.0):
        self._rt, self._id, self._secret = refresh_token, client_id, client_secret
        self._uri, self._timeout = token_uri, timeout
        self._token: str | None = None

    def get(self, *, force: bool = False) -> str:
        if self._token is None or force:
            self._token = self._refresh()
        return self._token

    def _refresh(self) -> str:
        try:
            r = httpx.post(self._uri, data={
                "grant_type": "refresh_token", "refresh_token": self._rt,
                "client_id": self._id, "client_secret": self._secret}, timeout=self._timeout)
        except httpx.HTTPError as e:
            raise DriveError("network", "I couldn't reach Google. Check your connection.") from e
        if r.status_code != 200:
            raise DriveError("auth", RECONNECT)
        return r.json()["access_token"]


# ---- tree scan ----------------------------------------------------------------
@dataclass
class TreeScan:
    files: int = 0
    bytes: int = 0
    skipped: list[str] = field(default_factory=list)
    paths: list[tuple[Path, str]] = field(default_factory=list)   # (file, relative posix path)


def scan_tree(root: Path) -> TreeScan:
    """What `upload_tree` would send: regular files, no symlinks, no hidden
    entries or dependency/VCS folders (listed in `skipped`, never silently lost)."""
    out = TreeScan()

    def walk(d: Path, rel: str):
        for p in sorted(d.iterdir(), key=lambda x: x.name.lower()):
            r = f"{rel}{p.name}"
            if p.is_symlink() or p.name.startswith(".") or p.name in _SKIP_NAMES:
                out.skipped.append(r)
            elif p.is_dir():
                walk(p, r + "/")
            elif p.is_file():
                out.files += 1
                out.bytes += p.stat().st_size
                out.paths.append((p, r))

    walk(root, "")
    return out


@dataclass
class UploadSummary:
    folder: DriveFile
    files: int = 0
    bytes: int = 0
    skipped: list[str] = field(default_factory=list)


def _received(resp: httpx.Response) -> int:
    """Bytes Drive holds for a resumable session, from a 308's `Range: bytes=0-N`."""
    rng = resp.headers.get("Range")
    return int(rng.rsplit("-", 1)[1]) + 1 if rng else 0


# ---- the client -----------------------------------------------------------------
Progress = Callable[[int, int], None]


class DriveClient:
    def __init__(self, tokens: TokenSource, *, api: str = API, retries: int = 4,
                 sleep: Callable[[float], None] = time.sleep, chunk_size: int = CHUNK,
                 multipart_max: int = MULTIPART_MAX, timeout: float = 60.0):
        if chunk_size % (256 * 1024):
            raise ValueError("chunk_size must be a multiple of 256 KiB")
        self._tok, self._api = tokens, api.rstrip("/")
        self._retries, self._sleep = retries, sleep
        self._chunk, self._multipart_max = chunk_size, multipart_max
        self._http = httpx.Client(timeout=timeout)

    def close(self) -> None:
        self._http.close()

    # --- transport -----------------------------------------------------------
    def _request(self, method: str, url: str, *, ok=(200,), stream: bool = False, **kw):
        """One call with auth, one token refresh on 401 and backoff on transient
        errors. Returns the response (streamed responses are the caller's to close)."""
        refreshed = False
        attempt = 0
        while True:
            cancel.check()
            headers = {**kw.get("headers", {}), "Authorization": f"Bearer {self._tok.get()}"}
            try:
                req = self._http.build_request(method, url, **{**kw, "headers": headers})
                with cancel.on_cancel(lambda: cancel.abort_httpx(self._http)):    # a Stop cuts the call at once
                    resp = self._http.send(req, stream=stream)
            except httpx.HTTPError as e:
                cancel.check()
                if attempt < self._retries:
                    self._backoff(attempt); attempt += 1
                    continue
                raise DriveError("network", "I couldn't reach Google Drive. Check your connection.") from e
            if resp.status_code in ok:
                return resp
            if stream:
                resp.read()
            err = _error_from(resp)
            resp.close()
            if resp.status_code == 401 and not refreshed:
                refreshed = True
                self._tok.get(force=True)
                continue
            if self._transient(resp) and attempt < self._retries:
                self._backoff(attempt); attempt += 1
                continue
            raise err

    @staticmethod
    def _transient(resp: httpx.Response) -> bool:
        if resp.status_code in (429, 500, 502, 503, 504):
            return True
        if resp.status_code == 403:
            try:
                errs = resp.json().get("error", {}).get("errors") or []
                return bool(errs) and errs[0].get("reason") in _RETRY_REASONS
            except Exception:  # noqa: BLE001
                return False
        return False

    def _backoff(self, attempt: int) -> None:
        (cancel.sleep if self._sleep is time.sleep else self._sleep)(min(1.0 * (2 ** attempt), 30.0))

    def _json(self, method: str, path: str, **kw) -> dict:
        return self._request(method, f"{self._api}{path}", **kw).json()

    # --- reading --------------------------------------------------------------
    def get(self, file_id: str) -> DriveFile:
        return _file(self._json("GET", f"/drive/v3/files/{file_id}", params={"fields": _FIELDS}))

    def _query(self, q: str, limit: int, page_size: int = 100) -> list[DriveFile]:
        out: list[DriveFile] = []
        token = None
        while len(out) < limit:
            params = {"q": q, "pageSize": min(page_size, limit - len(out)),
                      "fields": f"nextPageToken,files({_FIELDS})", "orderBy": "folder,name"}
            if token:
                params["pageToken"] = token
            data = self._json("GET", "/drive/v3/files", params=params)
            out += [_file(f) for f in data.get("files", [])]
            token = data.get("nextPageToken")
            if not token:
                break
        return out[:limit]

    def list_folder(self, folder_id: str = "root", limit: int = 50, *, page_size: int = 100) -> list[DriveFile]:
        return self._query(f"'{esc_q(folder_id)}' in parents and trashed = false", limit, page_size)

    def search(self, name: str, folder_id: str | None = None, limit: int = 25) -> list[DriveFile]:
        q = f"name contains '{esc_q(name)}' and trashed = false"
        if folder_id:
            q += f" and '{esc_q(folder_id)}' in parents"
        return self._query(q, limit)

    def find_folder(self, path: str) -> DriveFile | None:
        """A folder by name or `A/B/C` path from My Drive (case-insensitive). None if absent."""
        cur = DriveFile("root", "My Drive", FOLDER)
        for seg in [s for s in re.split(r"[/\\]+", path or "") if s.strip()]:
            hits = [f for f in self._query(
                f"name = '{esc_q(seg.strip())}' and mimeType = '{FOLDER}' and trashed = false "
                f"and '{esc_q(cur.id)}' in parents", 10)]
            hits += [f for f in self._query(
                f"name contains '{esc_q(seg.strip())}' and mimeType = '{FOLDER}' and trashed = false "
                f"and '{esc_q(cur.id)}' in parents", 25)
                if f.name.casefold() == seg.strip().casefold() and f.id not in {h.id for h in hits}]
            exact = [f for f in hits if f.name.casefold() == seg.strip().casefold()]
            if not exact:
                return None
            cur = exact[0]
        return cur

    # --- downloading ------------------------------------------------------------
    def download(self, f: DriveFile, dest_dir: Path, *, export: str | None = None,
                 progress: Progress | None = None, max_bytes: int = DEFAULT_MAX_BYTES) -> Path:
        """Save `f` into `dest_dir` (made if missing); never overwrites (a `(2)` suffix).
        Google Docs/Sheets/Slides are exported (docx/xlsx/pdf), or as `export`."""
        if f.is_folder:
            raise DriveError("bad_request", f"\"{f.name}\" is a folder. Ask for the files inside it.")
        if export and export.lower().lstrip(".") not in _EXPORT_CHOICES:
            raise DriveError("bad_request", f"I can export to {', '.join(sorted(_EXPORT_CHOICES))}, not \"{export}\".")
        if f.size is not None and f.size > max_bytes:
            raise DriveError("too_big", f"\"{f.name}\" is {human(f.size)}, over the {human(max_bytes)} limit.")
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        name = safe_name(f.name)
        if f.is_google_doc:
            mime, ext = (_EXPORT_CHOICES[export.lower().lstrip(".")] if export
                         else _EXPORT_DEFAULT.get(f.mime, ("application/pdf", ".pdf")))
            if not name.lower().endswith(ext):
                name += ext
            url, params = f"{self._api}/drive/v3/files/{f.id}/export", {"mimeType": mime}
        else:
            url, params = f"{self._api}/drive/v3/files/{f.id}", {"alt": "media"}
        target = dest_dir / unique_name(name, lambda n: (dest_dir / n).exists())
        part = target.with_name(target.name + ".part")
        resp = self._request("GET", url, params=params, stream=True)
        try:
            total = int(resp.headers.get("Content-Length") or f.size or 0)
            done = 0
            try:
                with open(part, "wb") as out, cancel.on_cancel(lambda: cancel.abort_httpx(self._http)):
                    for chunk in resp.iter_bytes(1 << 20):
                        cancel.check()
                        done += len(chunk)
                        if done > max_bytes:
                            raise DriveError("too_big", f"\"{f.name}\" is over the {human(max_bytes)} limit.")
                        out.write(chunk)
                        if progress:
                            progress(done, total or done)
                part.replace(target)
            except httpx.HTTPError as e:
                cancel.check()
                raise DriveError("network", "The connection dropped during the download.") from e
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        finally:
            resp.close()
        return target

    # --- uploading ----------------------------------------------------------------
    def ensure_folder(self, name: str, parent_id: str = "root") -> DriveFile:
        """The folder `name` under `parent_id` if it exists, else create it."""
        hit = [f for f in self._query(
            f"name = '{esc_q(name)}' and mimeType = '{FOLDER}' and trashed = false "
            f"and '{esc_q(parent_id)}' in parents", 5)]
        if hit:
            return hit[0]
        return self._create_folder(name, parent_id)

    def _create_folder(self, name: str, parent_id: str) -> DriveFile:
        return _file(self._json("POST", "/drive/v3/files", params={"fields": _FIELDS},
                                json={"name": name, "mimeType": FOLDER, "parents": [parent_id]}))

    def ensure_folder_path(self, path: str, parent_id: str = "root") -> DriveFile:
        cur = DriveFile(parent_id, "", FOLDER)
        for seg in [s.strip() for s in re.split(r"[/\\]+", path or "") if s.strip()]:
            cur = self.ensure_folder(seg, cur.id)
        return cur

    def _free_name(self, name: str, parent_id: str) -> str:
        siblings = {f.name for f in self._query(
            f"name contains '{esc_q(name.rsplit('.', 1)[0] if '.' in name else name)}' and trashed = false "
            f"and '{esc_q(parent_id)}' in parents", 1000)}
        return unique_name(name, lambda n: n in siblings)

    def upload_file(self, path: Path, parent_id: str = "root", *, name: str | None = None,
                    progress: Progress | None = None, max_bytes: int = DEFAULT_MAX_BYTES) -> DriveFile:
        """Upload one file as a NEW file. If the name is taken in that folder the new
        file gets a `(2)` suffix: nothing in Drive is ever overwritten."""
        path = Path(path)
        if not path.is_file():
            raise DriveError("bad_request", f"{path.name or path}: not a file I can upload.")
        size = path.stat().st_size
        if size > max_bytes:
            raise DriveError("too_big", f"\"{path.name}\" is {human(size)}, over the {human(max_bytes)} limit.")
        final = self._free_name(name or path.name, parent_id)
        meta = {"name": final, "parents": [parent_id]}
        if size <= self._multipart_max:
            return self._multipart(meta, path, size, progress)
        return self._resumable(meta, path, size, progress)

    def _multipart(self, meta: dict, path: Path, size: int, progress: Progress | None) -> DriveFile:
        boundary = "io-drive-" + os.urandom(8).hex()
        data = path.read_bytes()
        body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                f"{json.dumps(meta)}\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n"
                ).encode() + data + f"\r\n--{boundary}--".encode()
        out = self._json("POST", "/upload/drive/v3/files",
                         params={"uploadType": "multipart", "fields": _FIELDS},
                         content=body, headers={"Content-Type": f"multipart/related; boundary={boundary}"})
        if progress:
            progress(size, size)
        return _file(out)

    def _resumable(self, meta: dict, path: Path, size: int, progress: Progress | None) -> DriveFile:
        init = self._request("POST", f"{self._api}/upload/drive/v3/files",
                             params={"uploadType": "resumable", "fields": _FIELDS},
                             json=meta, headers={"X-Upload-Content-Length": str(size)})
        session = init.headers["Location"]
        sent = 0
        with open(path, "rb") as fh:
            while True:
                cancel.check()
                fh.seek(sent)
                chunk = fh.read(self._chunk)
                end = sent + len(chunk) - 1
                resp = self._put_chunk(session, chunk, sent, end, size)
                if resp.status_code in (200, 201):
                    if progress:
                        progress(size, size)
                    return _file(resp.json())
                sent = _received(resp)
                if progress:
                    progress(sent, size)

    def _put_chunk(self, session: str, chunk: bytes, start: int, end: int, total: int):
        rng = f"bytes {start}-{end}/{total}"
        attempt = 0
        while True:
            cancel.check()
            try:
                with cancel.on_cancel(lambda: cancel.abort_httpx(self._http)):
                    resp = self._http.put(session, content=chunk, headers={
                        "Content-Range": rng, "Authorization": f"Bearer {self._tok.get()}"})
            except httpx.HTTPError as e:
                cancel.check()
                resp = None
                err = DriveError("network", "The connection dropped during the upload.")
                cause = e
            else:
                if resp.status_code in (200, 201, 308):
                    return resp
                if resp.status_code == 401 and attempt == 0:
                    self._tok.get(force=True); attempt += 1
                    continue
                err = _error_from(resp)
                if not self._transient(resp):
                    raise err
                cause = None
            if attempt >= self._retries:
                raise err from cause
            self._backoff(attempt); attempt += 1
            # ask Drive how much it has, then carry on from there
            try:
                q = self._http.put(session, headers={"Content-Range": f"bytes */{total}",
                                                     "Authorization": f"Bearer {self._tok.get()}"})
            except httpx.HTTPError:
                continue
            if q.status_code in (200, 201):
                return q
            if q.status_code == 308:
                if _received(q) != start:
                    return q          # the caller re-seeks to what Drive has

    def upload_tree(self, root: Path, parent_id: str = "root", *,
                    progress: Callable[[str, int, int], None] | None = None,
                    max_bytes: int = DEFAULT_MAX_BYTES) -> UploadSummary:
        """Recreate the folder `root` under `parent_id` (a taken name gets `(2)`:
        existing folders are never merged into) and upload every file in it."""
        root = Path(root)
        scan = scan_tree(root)
        top = self._create_folder(self._free_name(root.name, parent_id), parent_id)
        ids = {"": top.id}
        done = 0
        for p, rel in scan.paths:
            cancel.check()
            parent_rel = rel.rsplit("/", 1)[0] if "/" in rel else ""
            parts = parent_rel.split("/") if parent_rel else []
            cur = ""
            for seg in parts:
                nxt = f"{cur}/{seg}" if cur else seg
                if nxt not in ids:
                    ids[nxt] = self._create_folder(seg, ids[cur]).id
                cur = nxt
            self.upload_file(p, ids[cur], max_bytes=max_bytes)
            done += 1
            if progress:
                progress(rel, done, scan.files)
        return UploadSummary(folder=top, files=scan.files, bytes=scan.bytes, skipped=scan.skipped)
