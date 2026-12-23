"""Pair the phone app with this desktop by QR code.

All deterministic — no model call anywhere:
- which addresses the phone could reach: interface inspection (psutil),
  Tailscale (100.64.0.0/10) first, then private LAN ranges; loopback, link-local,
  public and container/VM bridges are never offered;
- the QR: a plain link `http://<address>:<port>/phone?code=<one-time code>` a
  phone's camera opens; IO's own /phone page (service/phone_app.py) then offers
  the bundled APK and an `io-pair:v1?url=…&token=…` link the app handles. Drawn
  server-side by `segno` (pure Python, BSD-3) as inline SVG — no CDN, nothing
  leaves the machine. The code is NOT the token: it only opens /phone and the
  APK route, and only while the panel is open, unexpired and unpaired;
- the token: `secrets.token_urlsafe`, written to the gitignored
  config.local.toml (never config.toml), applied live so a rotate cuts old
  pairings off at once.

Every /pair route answers loopback callers only (the desktop window); a phone
holding the token still can't read or rotate it. The extra listening address
(`[service] remote_host`) is bound only when a token exists, and only from the
next start — nothing is exposed silently.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import time
import tomllib
from pathlib import Path
from urllib.parse import quote

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel

from io_assistant.service import phone_app

PAIR_SCHEME = "io-pair:v1"
PAIR_TTL_S = 300          # the QR hides itself after this, paired or not
PHONE_PATHS = ("/phone", "/phone/io.apk")
APK_FETCHES_PER_CODE = 10  # range/resume retries, not a free-for-all

_TAILNET = ipaddress.ip_network("100.64.0.0/10")
_LAN = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
# container / VM bridges: private addresses no phone can reach
_VIRTUAL = re.compile(
    r"^(docker|br-|veth|virbr|vmnet|vboxnet|cni|flannel|kube|lxc|lxd|podman|zt)"
    r"|vethernet|virtualbox|vmware|hyper-v|wsl", re.I)
_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost"}
_FORWARD_HEADERS = (b"x-forwarded-for", b"forwarded", b"x-real-ip", b"x-forwarded-host")


# ---- addresses -------------------------------------------------------------

def system_ifaddrs() -> dict[str, list[str]]:
    """{interface: [ip, …]} for interfaces that are up."""
    import psutil

    stats = psutil.net_if_stats()
    return {name: [a.address.split("%")[0] for a in addrs]
            for name, addrs in psutil.net_if_addrs().items()
            if stats.get(name) is None or stats[name].isup}


def _kind(ifname: str, ip: str) -> str | None:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if a.version != 4 or a.is_loopback or a.is_link_local:
        return None
    if a in _TAILNET:
        return "tailscale"
    if _VIRTUAL.search(ifname):
        return None
    if any(a in n for n in _LAN):
        return "lan"
    return None                     # public or odd: never offered


def reachable_addresses(ifaddrs: dict[str, list[str]]) -> list[dict]:
    """Addresses a phone on the user's own network could use, Tailscale first."""
    out = []
    for name, ips in ifaddrs.items():
        for ip in ips:
            k = _kind(name, ip)
            if k:
                label = "Tailscale" if k == "tailscale" else f"Local network ({name})"
                out.append({"ip": ip, "kind": k, "interface": name, "label": label})
    out.sort(key=lambda a: (a["kind"] != "tailscale", ipaddress.ip_address(a["ip"])))
    return out


def listen_addresses(config) -> list[str]:
    """What the runner binds: `host`, plus `remote_host` — but only when a token
    is set, so the service is never reachable from another device unauthenticated."""
    s = config.service
    out = [s.host]
    if (s.remote_host and s.remote_token and s.remote_host != s.host
            and s.host not in ("0.0.0.0", "::")):
        out.append(s.remote_host)
    return out


# ---- payload / token / qr ----------------------------------------------------

def new_token() -> str:
    return secrets.token_urlsafe(32)


def pair_payload(url: str, token: str) -> str:
    return f"{PAIR_SCHEME}?url={quote(url, safe='')}&token={quote(token, safe='')}"


def new_code() -> str:
    return secrets.token_urlsafe(18)


def phone_link(url: str, code: str) -> str:
    """What the QR holds: an ordinary link any camera app opens."""
    return f"{url}/phone?code={quote(code, safe='')}"


def code_valid(st, code: str) -> bool:
    """Right, unexpired, panel still open, nobody paired yet."""
    want = getattr(st, "pair_code", "")
    if not code or not want or not getattr(st, "pair_open", False) or getattr(st, "pair_paired", False):
        return False
    if time.monotonic() - st.pair_shown_at > PAIR_TTL_S:
        return False
    return secrets.compare_digest(code.encode("utf-8", "replace"), want.encode())


def _query_code(scope) -> str:
    from urllib.parse import parse_qs

    q = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
    return (q.get("code") or [""])[0]


def qr_svg(payload: str) -> str:
    import io

    import segno

    buf = io.BytesIO()
    segno.make(payload, error="m", micro=False).save(
        buf, kind="svg", xmldecl=False, svgns=True, omitsize=True, border=3,
        dark="#000", light="#fff")
    return buf.getvalue().decode("utf-8").strip()


# ---- config.local.toml --------------------------------------------------------

def set_local_keys(path: Path, table: str, values: dict[str, str]) -> None:
    """Set `[table] key = "value"` in a TOML file, keeping every other line and
    comment as it was. 0600 on POSIX: the file now holds a credential."""
    path = Path(path)
    lines = path.read_text().splitlines() if path.exists() else []
    header = re.compile(rf"^\s*\[\s*{re.escape(table)}\s*\]\s*(#.*)?$")
    start = next((i for i, ln in enumerate(lines) if header.match(ln)), None)
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"[{table}]")
        start = len(lines) - 1
    end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")),
               len(lines))
    for key, val in values.items():
        new = f"{key} = {json.dumps(val)}"
        keyre = re.compile(rf"^\s*{re.escape(key)}\s*=")
        hit = next((i for i in range(start + 1, end) if keyre.match(lines[i])), None)
        if hit is not None:
            lines[hit] = new
            continue
        at = end
        while at - 1 > start and not lines[at - 1].strip():
            at -= 1
        lines.insert(at, new)
        end += 1
    text = "\n".join(lines) + "\n"
    got = tomllib.loads(text).get(table, {})             # refuse to write a broken file
    assert all(got.get(k) == v for k, v in values.items())
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    if os.name == "posix":
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


# ---- who is calling -------------------------------------------------------------

def is_local_scope(scope) -> bool:
    """The desktop window itself: a loopback peer, a loopback Host (no DNS
    rebinding), and no proxy in between (a local reverse proxy such as
    `tailscale serve` would otherwise make every remote caller look local)."""
    client = scope.get("client") or ("", 0)
    if client[0] not in _LOOPBACK_HOSTS:
        return False
    host = ""
    for k, v in scope.get("headers") or ():
        if k in _FORWARD_HEADERS:
            return False
        if k == b"host":
            host = v.decode("latin-1")
    host = host[1:host.find("]")] if host.startswith("[") else host.rsplit(":", 1)[0]
    return host.lower() in _LOOPBACK_HOSTS


async def _send(send, status: int, ctype: str, body: bytes) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", ctype.encode()), (b"content-length", str(len(body)).encode()),
                            (b"cache-control", b"no-store"), (b"referrer-policy", b"no-referrer")]})
    await send({"type": "http.response.body", "body": body})


class RemoteAuth:
    """ASGI middleware: with a token set, every http AND websocket route but
    /health needs `Authorization: Bearer <token>` — except the desktop window on
    loopback. Reads the token live from app state, so a rotate applies at once."""

    def __init__(self, app, state):
        self.app, self.state = app, state

    async def __call__(self, scope, receive, send):
        st = self.state
        if scope["type"] == "http" and scope.get("path") in PHONE_PATHS and scope.get("method") == "GET":
            # The phone has no bearer token yet: the one-time code is the credential,
            # for these two routes only. A bad code gets the plain expired page.
            if not code_valid(st, _query_code(scope)):
                await _send(send, 403, "text/html; charset=utf-8", phone_app.expired_page().encode())
                return
            await self.app(scope, receive, send)
            return
        token = getattr(st, "remote_token", "")
        if (scope["type"] in ("http", "websocket") and token
                and scope.get("path") != "/health" and not is_local_scope(scope)):
            got = dict(scope.get("headers") or ()).get(b"authorization", b"")
            if not secrets.compare_digest(got, f"Bearer {token}".encode()):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                body = b'{"detail":"unauthorized"}'
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json"),
                                        (b"content-length", str(len(body)).encode())]})
                await send({"type": "http.response.body", "body": body})
                return
            if getattr(st, "pair_open", False):
                st.pair_paired = True                    # the phone got through
        await self.app(scope, receive, send)


# ---- routes ------------------------------------------------------------------------

class AddressIn(BaseModel):
    address: str


def register(app, config) -> None:
    st = app.state
    st.remote_token = config.service.remote_token
    st.listening = listen_addresses(config)
    st.pending_host = config.service.remote_host if config.service.remote_token else ""
    st.pair_open, st.pair_paired, st.pair_shown_at = False, False, 0.0
    st.pair_code, st.pair_url, st.pair_fetches = "", "", 0
    st.phone_dir = phone_app.default_dir()
    st.ifaddrs = system_ifaddrs
    if not hasattr(st, "local_config_path"):
        from io_assistant.config import config_source

        st.local_config_path = config_source().with_name("config.local.toml")
    port = config.service.port

    def _local(request: Request):
        if not is_local_scope(request.scope):
            raise HTTPException(status_code=403, detail="Pairing is only available on the desktop.")

    def _listening(ip: str) -> bool:
        return ip in st.listening or any(h in ("0.0.0.0", "::") for h in st.listening)

    def _addresses() -> list[dict]:
        try:
            raw = st.ifaddrs()
        except Exception:  # noqa: BLE001 — a missing/odd interface API: offer nothing
            raw = {}
        return [{**a, "listening": _listening(a["ip"])} for a in reachable_addresses(raw)]

    def _ours(ip: str) -> dict:
        a = next((a for a in _addresses() if a["ip"] == ip), None)
        if a is None:
            raise HTTPException(status_code=400, detail="That address isn't one of this computer's.")
        return a

    def _set_token(tok: str) -> None:
        set_local_keys(st.local_config_path, "service", {"remote_token": tok})
        st.remote_token = tok

    def _ensure_token() -> None:
        if not st.remote_token:
            _set_token(new_token())

    def _remote_now() -> str:
        return next((h for h in st.listening[1:]), "")

    def _status() -> dict:
        addrs = _addresses()
        return {
            "token_set": bool(st.remote_token),
            "port": port,
            "addresses": addrs,
            "loopback_only": not any(a["listening"] for a in addrs),
            "pending_host": st.pending_host,
            "needs_restart": st.pending_host != _remote_now()
                             and not (st.pending_host and _listening(st.pending_host)),
        }

    def _expired() -> bool:
        return st.pair_open and time.monotonic() - st.pair_shown_at > PAIR_TTL_S

    @app.get("/pair")
    def pair_get(request: Request):
        _local(request)
        return _status()

    @app.post("/pair/bind")
    def pair_bind(body: AddressIn, request: Request):
        _local(request)
        _ours(body.address)
        _ensure_token()                    # never listen beyond loopback without one
        set_local_keys(st.local_config_path, "service", {"remote_host": body.address})
        st.pending_host = body.address
        return _status()

    @app.post("/pair/unbind")
    def pair_unbind(request: Request):
        _local(request)
        set_local_keys(st.local_config_path, "service", {"remote_host": ""})
        st.pending_host = ""
        return _status()

    @app.post("/pair/show")
    def pair_show(body: AddressIn, request: Request):
        _local(request)
        a = _ours(body.address)
        if not a["listening"]:
            raise HTTPException(status_code=409,
                                detail="IO isn't listening on that address yet — allow it, then restart IO.")
        _ensure_token()
        url = f"http://{a['ip']}:{port}"
        st.pair_code, st.pair_url, st.pair_fetches = new_code(), url, 0
        payload = phone_link(url, st.pair_code)           # a link; the token is not in it
        st.pair_open, st.pair_paired, st.pair_shown_at = True, False, time.monotonic()
        return {"url": url, "payload": payload, "svg": qr_svg(payload), "expires_in": PAIR_TTL_S}

    @app.get("/pair/status")
    def pair_status(request: Request):
        _local(request)
        if _expired():
            st.pair_open = False
            return {"open": False, "paired": st.pair_paired, "expired": True}
        return {"open": st.pair_open, "paired": st.pair_paired, "expired": False}

    @app.post("/pair/hide")
    def pair_hide(request: Request):
        _local(request)
        st.pair_open, st.pair_code = False, ""
        return {"ok": True}

    @app.post("/pair/rotate")
    def pair_rotate(request: Request):
        _local(request)
        _set_token(new_token())
        st.pair_open, st.pair_paired, st.pair_code = False, False, ""
        return {"ok": True}

    # ---- the phone's side: opened by camera, authorised by the code alone ----

    _NOSTORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}

    def _expired_response():
        return HTMLResponse(phone_app.expired_page(), status_code=403, headers=_NOSTORE)

    @app.get("/phone", include_in_schema=False)
    def phone_page(request: Request, code: str = ""):
        if not code_valid(st, code):
            return _expired_response()
        link = pair_payload(st.pair_url, st.remote_token)
        return HTMLResponse(phone_app.page(status=phone_app.check_apk(st.phone_dir), code=code,
                                           pair_link=link), headers=_NOSTORE)

    @app.get("/phone/io.apk", include_in_schema=False)
    def phone_apk(request: Request, code: str = ""):
        if not code_valid(st, code):
            return PlainTextResponse("Expired. Show a new QR on your desktop.", status_code=403,
                                     headers=_NOSTORE)
        status = phone_app.check_apk(st.phone_dir)
        if not status.ok:
            return PlainTextResponse(
                phone_app.REASONS[status.reason], headers=_NOSTORE,
                status_code=404 if status.reason == "missing" else 409)
        if st.pair_fetches >= APK_FETCHES_PER_CODE:
            return PlainTextResponse("Download limit reached. Show a new QR on your desktop.",
                                     status_code=403, headers=_NOSTORE)
        st.pair_fetches += 1
        return FileResponse(status.path, media_type="application/vnd.android.package-archive",
                            filename="IO.apk", headers=_NOSTORE)

    # ---- the paired phone's updater: bearer token (RemoteAuth), never the one-time code ----

    def _bundled():
        """(ApkStatus, ApkVersion) of the APK this desktop would hand out, or None."""
        from io_assistant.service import apk_info

        status = phone_app.check_apk(st.phone_dir)
        if not status.ok:
            return None
        try:
            return status, apk_info.read_apk_version(status.path)
        except apk_info.ApkInfoError:
            return None

    @app.get("/phone/version", include_in_schema=False)
    def phone_version():
        """Which phone build this desktop carries. The phone compares it with
        its own and, if newer, offers "Update available". 404 = nothing bundled
        (or it failed its checksum): the phone then says nothing."""
        b = _bundled()
        if b is None:
            raise HTTPException(status_code=404, detail="no phone app bundled")
        status, v = b
        return JSONResponse(
            {"versionName": v.version_name, "versionCode": v.version_code, "size": status.size,
             "sha256": phone_app.apk_sha256(status.path), "path": "/phone/app.apk"},
            headers=_NOSTORE)

    @app.get("/phone/app.apk", include_in_schema=False)
    def phone_app_apk():
        b = _bundled()
        if b is None:
            raise HTTPException(status_code=404, detail="no phone app bundled")
        return FileResponse(b[0].path, media_type="application/vnd.android.package-archive",
                            filename="IO.apk", headers=_NOSTORE)
