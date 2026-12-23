"""A real local HTTP server speaking the slice of Google Drive v3 (and the OAuth
token endpoint) that IO's Drive client uses: list/search, metadata, download,
export, folder create, multipart + resumable upload. Tests point the client's
`api` / `token_uri` at it — a real socket, not a mock of IO's code.

Controls for tests: `fail_next(substr, status, reason, times)` injects an error
on the next requests whose path contains `substr`; `expire_tokens()` makes the
current access token invalid (401); `revoke()` makes the refresh token invalid
(invalid_grant); `storage_full` makes uploads fail with a quota error."""
from __future__ import annotations

import json
import re
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FOLDER = "application/vnd.google-apps.folder"
GDOC = "application/vnd.google-apps.document"
GSHEET = "application/vnd.google-apps.spreadsheet"
GSLIDES = "application/vnd.google-apps.presentation"


class FakeDrive:
    def __init__(self, refresh_token="rt-good", client_id="cid", client_secret="csecret"):
        self.refresh_token = refresh_token
        self.client_id, self.client_secret = client_id, client_secret
        self.files: dict[str, dict] = {}
        self.sessions: dict[str, dict] = {}
        self.requests: list[tuple[str, str]] = []      # (method, path?query)
        self.token_requests: list[dict] = []
        self.exports: dict[tuple[str, str], bytes] = {}   # (file id, mime) -> content
        self.storage_full = False
        self.revoked = False
        self._valid_tokens: set[str] = set()
        self._token_n = 0
        self._fails: list[dict] = []
        self._n = 0
        self._lock = threading.Lock()
        self.chunk_log: list[str] = []                 # Content-Range of each resumable PUT
        self.stalled, self.release = threading.Event(), threading.Event()
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            # ---- plumbing
            def _send(self, code, obj=None, headers=None, raw=None, ctype="application/json"):
                body = raw if raw is not None else (json.dumps(obj).encode() if obj is not None else b"")
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def _err(self, code, reason, message="error"):
                self._send(code, {"error": {"code": code, "message": message,
                                            "errors": [{"reason": reason, "message": message}]}})

            def _body(self) -> bytes:
                n = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(n) if n else b""

            def _injected(self) -> bool:
                with outer._lock:
                    for f in outer._fails:
                        if f["substr"] in self.path and f["times"] > 0:
                            f["times"] -= 1
                            self._err(f["status"], f["reason"], f["reason"])
                            return True
                return False

            def _authed(self) -> bool:
                tok = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
                if tok in outer._valid_tokens:
                    return True
                self._err(401, "authError", "Invalid Credentials")
                return False

            def _route(self, method):
                u = urllib.parse.urlsplit(self.path)
                q = dict(urllib.parse.parse_qsl(u.query))
                outer.requests.append((method, self.path))
                body = self._body() if method in ("POST", "PUT", "PATCH") else b""
                if u.path == "/token":
                    return self._token(body)
                if not self._authed() or self._injected():
                    return
                if outer.stall_uploads and u.path.startswith("/upload"):
                    outer.stalled.set()                  # the caller is now blocked on the server
                    outer.release.wait(10)
                return outer._handle(self, method, u.path, q, body)

            def _token(self, body):
                form = dict(urllib.parse.parse_qsl(body.decode()))
                outer.token_requests.append(form)
                if (outer.revoked or form.get("refresh_token") != outer.refresh_token
                        or form.get("client_id") != outer.client_id):
                    return self._send(400, {"error": "invalid_grant",
                                            "error_description": "Token has been expired or revoked."})
                with outer._lock:
                    outer._token_n += 1
                    tok = f"at-{outer._token_n}"
                    outer._valid_tokens.add(tok)
                self._send(200, {"access_token": tok, "expires_in": 3599, "token_type": "Bearer"})

            def do_GET(self):
                self._route("GET")

            def do_POST(self):
                self._route("POST")

            def do_PUT(self):
                self._route("PUT")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self._server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.token_uri = f"{self.base}/token"
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self._thread.start()

    # ---- test controls ----------------------------------------------------
    stall_uploads = False

    def close(self):
        self._server.shutdown()      # poll_interval below keeps this quick
        self._server.server_close()

    def expire_tokens(self):
        self._valid_tokens.clear()

    def revoke(self):
        self.revoked = True
        self._valid_tokens.clear()

    def fail_next(self, substr: str, status: int, reason: str = "backendError", times: int = 1):
        self._fails.append({"substr": substr, "status": status, "reason": reason, "times": times})

    def add(self, name, content=b"", *, mime="text/plain", parents=("root",), id=None,
            trashed=False, size=None) -> dict:
        self._n += 1
        fid = id or f"f{self._n}"
        f = {"id": fid, "name": name, "mimeType": mime, "parents": list(parents),
             "modifiedTime": "2026-12-01T10:00:00.000Z", "trashed": trashed,
             "size": str(len(content) if size is None else size) if mime != FOLDER
                     and not mime.startswith("application/vnd.google-apps.") else None,
             "webViewLink": f"https://drive.example/{fid}", "_content": content}
        self.files[fid] = f
        return f

    def folder(self, name, parents=("root",), id=None):
        return self.add(name, mime=FOLDER, parents=parents, id=id)

    def named(self, name, parent=None):
        return [f for f in self.files.values() if f["name"] == name
                and (parent is None or parent in f["parents"]) and not f["trashed"]]

    @staticmethod
    def public(f: dict) -> dict:
        return {k: v for k, v in f.items() if not k.startswith("_") and v is not None}

    # ---- the Drive API ----------------------------------------------------
    def _match(self, f: dict, q: str) -> bool:
        for clause in re.split(r"\s+and\s+", q.strip()):
            clause = clause.strip()
            if not clause:
                continue
            m = re.fullmatch(r"trashed\s*=\s*(true|false)", clause)
            if m:
                if f["trashed"] != (m[1] == "true"):
                    return False
                continue
            m = re.fullmatch(r"'([^']+)'\s+in\s+parents", clause)
            if m:
                if m[1] not in f["parents"]:
                    return False
                continue
            m = re.fullmatch(r"name\s*(=|contains)\s*'((?:[^'\\]|\\.)*)'", clause)
            if m:
                want = m[2].replace("\\'", "'").replace("\\\\", "\\")
                if m[1] == "=" and f["name"] != want:
                    return False
                if m[1] == "contains" and want.lower() not in f["name"].lower():
                    return False
                continue
            m = re.fullmatch(r"mimeType\s*(=|!=)\s*'([^']+)'", clause)
            if m:
                if (f["mimeType"] == m[2]) != (m[1] == "="):
                    return False
                continue
            raise ValueError(f"fake drive can't parse query clause: {clause!r}")
        return True

    def _handle(self, h, method, path, q, body):
        if path == "/drive/v3/files" and method == "GET":
            size = int(q.get("pageSize", 100))
            start = int(q.get("pageToken") or 0)
            hits = [f for f in self.files.values() if self._match(f, q.get("q", ""))]
            hits.sort(key=lambda f: (f["mimeType"] != FOLDER, f["name"].lower()))
            page = hits[start:start + size]
            out = {"files": [self.public(f) for f in page]}
            if start + size < len(hits):
                out["nextPageToken"] = str(start + size)
            return h._send(200, out)
        m = re.fullmatch(r"/drive/v3/files/([^/]+)", path)
        if m and method == "GET":
            fid = m[1]
            if fid == "root":
                return h._send(200, {"id": "root", "name": "My Drive", "mimeType": FOLDER})
            f = self.files.get(fid)
            if f is None or f["trashed"]:
                return h._err(404, "notFound", "File not found")
            if q.get("alt") == "media":
                if f["mimeType"].startswith("application/vnd.google-apps."):
                    return h._err(403, "fileNotDownloadable", "Only files with binary content can be downloaded.")
                return h._send(200, raw=f["_content"], ctype="application/octet-stream")
            return h._send(200, self.public(f))
        m = re.fullmatch(r"/drive/v3/files/([^/]+)/export", path)
        if m and method == "GET":
            f = self.files.get(m[1])
            if f is None:
                return h._err(404, "notFound")
            mime = q.get("mimeType", "")
            data = self.exports.get((m[1], mime), f"EXPORT:{mime}:".encode() + f["_content"])
            if len(data) > 10 * 1024 * 1024:
                return h._err(403, "exportSizeLimitExceeded", "too large")
            return h._send(200, raw=data, ctype=mime)
        if path == "/drive/v3/files" and method == "POST":
            meta = json.loads(body or b"{}")
            return h._send(200, self.public(self._create(meta, b"")))
        if path == "/upload/drive/v3/files" and method == "POST":
            if self.storage_full:
                return h._err(403, "storageQuotaExceeded", "The user's Drive storage quota has been exceeded.")
            kind = q.get("uploadType")
            if kind == "multipart":
                meta, data = self._parse_multipart(h.headers.get("Content-Type", ""), body)
                return h._send(200, self.public(self._create(meta, data)))
            if kind == "resumable":
                meta = json.loads(body or b"{}")
                sid = f"sess{len(self.sessions) + 1}"
                self.sessions[sid] = {"meta": meta, "data": bytearray(),
                                      "total": int(h.headers.get("X-Upload-Content-Length") or 0)}
                return h._send(200, {}, headers={"Location": f"{self.base}/upload/session/{sid}"})
        m = re.fullmatch(r"/upload/session/([^/]+)", path)
        if m and method == "PUT":
            return self._resumable_put(h, m[1], body)
        return h._err(404, "notFound", f"fake drive: no route {method} {path}")

    def _create(self, meta: dict, data: bytes) -> dict:
        f = self.add(meta.get("name", "Untitled"), data, mime=meta.get("mimeType", "application/octet-stream"),
                     parents=tuple(meta.get("parents") or ["root"]))
        return f

    @staticmethod
    def _parse_multipart(ctype: str, body: bytes):
        boundary = re.search(r'boundary="?([^";]+)"?', ctype)[1].encode()
        parts = [p for p in body.split(b"--" + boundary) if p.strip(b"-\r\n")]
        meta = json.loads(parts[0].split(b"\r\n\r\n", 1)[1].rstrip(b"\r\n"))
        data = parts[1].split(b"\r\n\r\n", 1)[1]
        if data.endswith(b"\r\n"):
            data = data[:-2]
        return meta, data

    def _resumable_put(self, h, sid, body):
        s = self.sessions.get(sid)
        if s is None:
            return h._err(404, "notFound", "no such upload session")
        cr = h.headers.get("Content-Range", "")
        self.chunk_log.append(cr)
        if cr.startswith("bytes */"):                 # a status query
            have = len(s["data"])
            hdr = {"Range": f"bytes=0-{have - 1}"} if have else {}
            return h._send(308, {}, headers=hdr)
        m = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", cr)
        if not m:
            return h._err(400, "badRequest", "bad Content-Range")
        start, end, total = int(m[1]), int(m[2]), int(m[3])
        if start != len(s["data"]):
            return h._err(400, "badRequest", f"expected offset {len(s['data'])}, got {start}")
        s["data"].extend(body)
        if end + 1 >= total:
            f = self._create(s["meta"], bytes(s["data"]))
            return h._send(200, self.public(f))
        return h._send(308, {}, headers={"Range": f"bytes=0-{end}"})
