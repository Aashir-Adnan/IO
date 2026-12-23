from __future__ import annotations

import base64
import importlib.util
import json
import os
import sys
import threading
import time
from pathlib import Path

import httpx
import uvicorn

from io_assistant._env import load_env_once
from io_assistant.config import Config

load_env_once()

__all__ = ["run_service", "open_window", "error_dialog", "raise_window"]

# The live pywebview window in THIS process (None in a headless `io serve`).
# Set by open_window; read by the /window/raise endpoint so a second launch
# focuses the existing window instead of opening a browser.
_WINDOW = None


# The small always-on-top pending-tasks window (None until opened / after close).
_TASKS_WINDOW = None
_TASKS_SIZE = (340, 520)


class TasksApi:
    """js_api of the tasks window: just a close button (the window is frameless)."""

    def close(self):
        w = _TASKS_WINDOW
        if w is not None:
            try:
                w.destroy()
            except Exception:
                pass


_QT_APP = None


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _gui() -> str | None:
    """pywebview backend. Linux: GTK if PyGObject is importable, else Qt (the
    pywebview[qt] wheels in pyproject). Elsewhere pywebview's default."""
    if not sys.platform.startswith("linux"):
        return None
    if _has_module("gi"):
        return "gtk"
    return "qt" if _has_module("qtpy") else None


def _start_webview(func=None) -> None:
    """webview.start() with an explicit backend; on Linux+Qt the app id is
    "io" so the window matches io.desktop (icon, taskbar, Hyprland rules).
    `func` runs on a background thread once the GUI loop is up."""
    import webview

    gui = _gui()
    if gui == "qt":
        _prepare_qt()
    args = (func,) if func else ()
    webview.start(*args, gui=gui) if gui else webview.start(*args)


# ── waiting screen ──────────────────────────────────────────────────────────
# Shown the instant the window opens, while the database, the model server and
# the service come up behind it. Nexus (thinking) is inlined from the frontend
# so the screen needs nothing served — the service isn't up yet.
_STEP_TEXT = {
    "database": "Starting the database",
    "models": "Waking the local model",
    "search": "Starting web search",
    "service": "Starting IO",
}


def waiting_html() -> str:
    from io_assistant.service.bootstrap import project_root

    try:
        nexus = (project_root() / "frontend" / "components" / "blackhole.js").read_text()
        nexus = nexus.replace("</script", "<\\/script")
    except OSError:
        nexus = ""
    # html= pages can't load /app/ fonts by URL, so inline the bundled Sora as a
    # data: URI (offline, ~150 KB). Unbounded (~1 MB as base64) is left out to
    # stay well under Qt WebEngine's 2 MB setHtml limit.
    try:
        sora = base64.b64encode(
            (project_root() / "frontend" / "vendor" / "fonts" / "Sora-VF.ttf").read_bytes()
        ).decode()
        font_face = (
            '@font-face{font-family:"Sora";font-weight:100 800;'
            f'src:url("data:font/ttf;base64,{sora}") format("truetype")}}'
        )
    except OSError:
        font_face = ""
    try:
        fail_js = (project_root() / "frontend" / "components" / "launchfail.js").read_text()
        fail_js = fail_js.replace("</script", "<\\/script")
    except OSError:
        fail_js = ""
    steps = json.dumps(_STEP_TEXT)
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>IO</title>
<style>
  {font_face}
  html,body{{margin:0;height:100%;background:#000;color:#ece9f5;overflow:hidden;
    font:300 14px/1.5 "Sora",sans-serif;-webkit-user-select:none;user-select:none}}
  #stage{{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;
    justify-content:center;gap:18px}}
  #nexus{{position:relative;width:min(86vw,720px);height:min(40vh,340px)}}
  #msg{{letter-spacing:.14em;text-transform:uppercase;font-size:11px;font-weight:500;color:#8a84a3}}
  #err{{display:none;max-width:520px;text-align:center;color:#b4aec8;
    flex-direction:column;align-items:center;gap:10px;-webkit-user-select:text;user-select:text}}
  body.failed #msg{{color:#f0a6b8}} body.failed #err{{display:flex}}
  .fh{{font-size:15px;font-weight:400;color:#ece9f5}}
  .fd{{font-size:13px;line-height:1.5;white-space:pre-wrap}}
  .fbar{{width:min(78vw,360px);height:6px;border-radius:99px;background:rgba(255,255,255,.09);
    overflow:hidden;margin-top:4px}}
  .ffill{{height:100%;border-radius:99px;background:#a78bfa}}
  .fline{{font-size:12px;color:#8a84a3;font-variant-numeric:tabular-nums}}
  .fbtns{{display:flex;gap:10px;margin-top:6px}}
  .fbtn{{font:500 13px "Sora",sans-serif;color:#ece9f5;cursor:pointer;padding:9px 18px;
    border-radius:10px;border:1px solid rgba(255,255,255,.14);background:rgba(255,255,255,.07);
    -webkit-backdrop-filter:blur(14px);backdrop-filter:blur(14px)}}
  .fbtn:hover{{background:rgba(255,255,255,.12)}}
  .fbtn.primary{{color:#c9bdfd;border-color:rgba(167,139,250,.4);background:rgba(167,139,250,.18)}}
  .fbtn.primary:hover{{background:rgba(167,139,250,.28)}}
  .fbtn:focus-visible{{outline:2px solid #a78bfa;outline-offset:2px}}
  .fcmd{{margin-top:8px;font-size:11px;color:#6f6a86;display:flex;gap:8px;align-items:baseline}}
  .fcmd code{{font:400 11px "IBM Plex Mono",ui-monospace,monospace;color:#8a84a3}}
  @media (prefers-reduced-motion:no-preference){{
    .ffill{{transition:width .25s ease}} .fbtn{{transition:background .13s ease}}
  }}
  #drag{{position:absolute;top:0;left:0;right:0;height:40px;-webkit-app-region:drag}}
</style></head><body>
<div id="drag" class="pywebview-drag-region"></div>
<div id="stage"><div id="nexus"></div><div id="msg">Starting IO</div><div id="err"></div></div>
<script type="module">
{nexus}
{fail_js}
try {{ window.__nexus = BlackHole(document.getElementById("nexus"),
  {{ variant: "nexus", mode: "thinking", fill: true }}); }} catch (e) {{}}
const STEPS = {steps}, live = new Set();
window.ioStep = (name, state) => {{
  if (state === "start") live.add(name); else live.delete(name);
  const cur = [...live].pop();
  document.getElementById("msg").textContent = (cur && STEPS[cur]) || "Starting IO";
}};
const panel = mountLaunchFail(document.getElementById("err"),
  () => window.pywebview && window.pywebview.api);
window.ioFail = (payload) => {{
  document.body.classList.add("failed");
  document.getElementById("msg").textContent = "IO can't start";
  panel.fail(payload);
  window.__nexus && window.__nexus.setMode("standby");
}};
window.ioPull = (state) => {{
  document.getElementById("msg").textContent =
    state.state === "pulling" ? "Getting IO ready" : "IO can't start";
  panel.pull(state);
}};
window.ioRetrying = () => {{
  document.body.classList.remove("failed");
  document.getElementById("msg").textContent = "Starting IO";
  panel.clear();
  window.__nexus && window.__nexus.setMode("thinking");
}};
</script></body></html>"""


def _prepare_qt() -> None:
    """Create the QApplication pywebview will reuse, named "io". WebEngine must
    be imported before any QApplication exists, or Qt refuses to load it.
    IO's own window may play its own voice without a click first: a spoken
    "Hey IO" command has no gesture, and Chromium would keep the AudioContext
    suspended (the reply would never be heard)."""
    flag = "--autoplay-policy=no-user-gesture-required"
    cur = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if flag not in cur:
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (cur + " " + flag).strip()
    try:
        import qtpy.QtWebEngineWidgets  # noqa: F401  (order matters)
        from qtpy.QtWidgets import QApplication

        global _QT_APP              # keep it alive until pywebview picks it up
        _QT_APP = QApplication.instance() or QApplication([sys.argv[0] or "io"])
        _QT_APP.setApplicationName("IO")
        _QT_APP.setDesktopFileName("io")
    except Exception:
        pass


def open_tasks_window(app_url: str) -> bool:
    """Open the compact pending-tasks window, or focus it if it is already open.
    Frameless, always on top, bottom-right of the screen, and - like every IO
    window - not draggable. Route `#tasks` renders only the task list."""
    global _TASKS_WINDOW
    import webview

    if _TASKS_WINDOW is not None:
        try:
            _TASKS_WINDOW.restore()
            _TASKS_WINDOW.show()
            return True
        except Exception:
            _TASKS_WINDOW = None
    w, h = _TASKS_SIZE
    x = y = None
    try:
        scr = webview.screens[0]
        x, y = scr.width - w - 24, scr.height - h - 72      # 72: room for the taskbar
    except Exception:
        pass
    win = webview.create_window(
        "IO tasks", app_url.split("#")[0] + "#tasks", width=w, height=h, x=x, y=y,
        on_top=True, frameless=True, resizable=False, easy_drag=False,
        background_color="#000000", js_api=TasksApi(),
    )

    def _closed():
        global _TASKS_WINDOW
        _TASKS_WINDOW = None

    try:
        win.events.closed += _closed
    except Exception:
        pass
    _TASKS_WINDOW = win
    return True


def raise_window() -> bool:
    """Bring the desktop window to the foreground. False if this process has
    no window (headless service)."""
    w = _WINDOW
    if w is None:
        return False
    try:
        w.restore()
    except Exception:
        pass
    if os.name == "nt":  # pragma: no cover - Windows GUI
        try:
            import ctypes

            hwnd = int(getattr(getattr(w, "native", None), "Handle", 0) or 0)
            if hwnd:
                user32 = ctypes.windll.user32
                user32.ShowWindow(hwnd, 9)          # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
    return True


def error_dialog(message: str) -> None:
    """Show a fatal-startup message in a small window (or print if pywebview is
    unavailable)."""
    try:
        import webview

        safe = (message or "").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")
        webview.create_window(
            "IO — can't start", html=(
                "<body style='font:15px system-ui;margin:0;padding:32px;"
                "background:#000;color:#ece9f5'>"
                "<h2 style='margin:0 0 12px'>IO can't start</h2>"
                f"<p style='color:#b4aec8;line-height:1.5'>{safe}</p></body>"),
            width=520, height=260)
        _start_webview()
    except Exception:
        print(message)


def bind_sockets(config: Config) -> list | None:
    """Sockets for `host` plus the phone-pairing `remote_host` (only with a
    token; see pairing.listen_addresses). None = the single-host default, left to
    uvicorn exactly as before. A remote address that can't be bound (Tailscale
    down, the IP changed) is skipped: IO still starts, on loopback only."""
    import socket

    from io_assistant.service.pairing import listen_addresses

    hosts = listen_addresses(config)
    if len(hosts) == 1:
        return None
    socks = []
    for i, h in enumerate(hosts):
        s = socket.socket(socket.AF_INET6 if ":" in h else socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((h, config.service.port))
        except OSError:
            s.close()
            if i == 0:
                raise
            print(f"io: couldn't listen on {h}:{config.service.port}; phone access is off this run")
            continue
        s.set_inheritable(True)
        socks.append(s)
    return socks


def run_service(config: Config, *, block: bool = True):
    from io_assistant.service.app import create_app

    app = create_app(config)
    socks = bind_sockets(config)
    if socks is not None:
        app.state.listening = [s.getsockname()[0] for s in socks]
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=config.service.host,
            port=config.service.port,
            log_level="warning",
            # a windowed PyInstaller build has no stdout — uvicorn's colourised
            # log formatter calls sys.stdout.isatty() and crashes. Disable its
            # dictConfig-based logging entirely.
            log_config=None,
        )
    )
    if block:
        server.run(sockets=socks)
        return None

    thread = threading.Thread(target=server.run, kwargs={"sockets": socks}, daemon=True)
    thread.start()
    base = f"http://{config.service.host}:{config.service.port}"
    for _ in range(100):
        try:
            if httpx.get(f"{base}/health", timeout=0.5).json().get("ok"):
                break
        except Exception:
            pass
        time.sleep(0.1)
    return server, thread


def _geometry_path() -> Path:
    return Path(os.path.expanduser("~/.local/share/io")) / "window.json"


def _load_geometry() -> dict:
    try:
        return json.loads(_geometry_path().read_text())
    except Exception:
        return {}


def _save_geometry(window) -> None:
    try:
        p = _geometry_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({
            "width": int(window.width), "height": int(window.height),
            "x": int(window.x), "y": int(window.y),
        }))
    except Exception:
        pass


def fail_payload(e: Exception) -> dict:
    """What the launch screen shows for a boot failure."""
    if hasattr(e, "payload"):
        return e.payload()
    msg = getattr(e, "message", None) or str(e) or e.__class__.__name__
    return {"kind": "error", "headline": msg, "detail": "", "models": [],
            "command": "", "link": None, "retry": True}


def boot_until_ready(boot, report, *, show_fail, retry: threading.Event,
                     is_open=lambda: True, on_retry=lambda: None) -> bool:
    """Run `boot`; on failure show it and wait for Try again (or a finished
    download, which sets `retry`), then run it again. True once boot passes;
    False if the failure has no retry or the window closed meanwhile."""
    while True:
        try:
            boot(report)
            return True
        except Exception as e:  # noqa: BLE001 — shown to the user, window stays
            payload = fail_payload(e)
            retry.clear()
            show_fail(payload)
            if not payload.get("retry", True):
                return False
            while not retry.wait(0.5):
                if not is_open():
                    return False
            on_retry()


def dialog_types(kind: str) -> tuple[str, ...]:
    """File-dialog filters for the ask bar's "+" menu: pictures only, or any file.
    Plain data, no model. (pywebview wants 'Label (*.a;*.b)' strings.)"""
    if kind == "image":
        return ("Pictures (*.png;*.jpg;*.jpeg;*.gif;*.webp;*.heic;*.bmp)",)
    return ("All files (*.*)",)


def open_window(url: str, *, title: str = "IO", fullscreen: bool = True,
                boot=None, ollama_url: str = "http://localhost:11434") -> None:
    """Open the IO window at `url`. With `boot(report)`, the window opens at
    once on the waiting screen; boot runs on a background thread (reporting
    its steps to the screen) and the window moves to `url` when it returns.
    A BootstrapError from boot is shown on the waiting screen, with the action
    that fixes it (Download / Get Ollama / Try again); after a finished
    download or a click on Try again, boot runs again and startup carries on."""
    try:
        import webview
    except Exception as e:  # pragma: no cover - platform dependent
        raise RuntimeError(
            "pywebview is not available — the IO desktop window can't open. "
            "Install it with `uv sync` (or `pip install pywebview`)."
        ) from e

    state = {"acrylic": False}

    class _Api:
        def pick_folder(self):
            try:
                res = window.create_file_dialog(webview.FOLDER_DIALOG)
            except Exception:
                return None
            if not res:
                return None
            return res[0] if isinstance(res, (list, tuple)) else res

        def pick_files(self, kind="file"):
            """Native multi-file dialog for the ask bar's "+" menu. Returns absolute
            paths (the library's POST /files then registers them on send)."""
            try:
                res = window.create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=True, file_types=dialog_types(kind))
            except Exception:
                return []
            return [str(p) for p in (res or [])]

        def minimize(self):
            try:
                window.minimize()
            except Exception:
                pass

        def close(self):
            try:
                window.destroy()
            except Exception:
                pass

        def toggle_fullscreen(self):
            try:
                window.toggle_fullscreen()
            except Exception:
                pass
            return self.is_fullscreen()

        def is_fullscreen(self):
            try:
                return bool(getattr(window, "fullscreen", False))
            except Exception:
                return False

        def effects(self):
            return dict(state)

        def open_tasks(self):
            try:
                return open_tasks_window(url)
            except Exception:
                return False

        # ── launch-screen actions (the page can only ask for these) ──
        def pull_model(self):
            """The user clicked Download: ask the local Ollama to pull the
            models the current failure named (never a name from the page)."""
            names = [m["name"] for m in (launch["fail"] or {}).get("models", [])]
            return bool(names) and puller.start(names)

        def cancel_pull(self):
            puller.cancel()

        def retry(self):
            retry.set()

        def open_link(self, key):
            from io_assistant.service.bootstrap import LINKS
            url_ = LINKS.get(key)
            if not url_:
                return False
            try:
                import webbrowser
                return bool(webbrowser.open(url_))
            except Exception:
                return False

    launch = {"fail": None}
    retry = threading.Event()

    def _js(call: str) -> None:
        try:
            window.evaluate_js(call)
        except Exception:
            pass

    def _show_fail(payload):
        launch["fail"] = payload
        _js(f"window.ioFail && window.ioFail({json.dumps(payload)})")

    def _pull_finished(st):
        if st.get("state") == "done":
            retry.set()          # model is in: carry on starting, no second click

    from io_assistant.service.modelpull import ModelPuller
    puller = ModelPuller(
        ollama_url,
        on_update=lambda st: _js(f"window.ioPull && window.ioPull({json.dumps(st)})"),
        on_finish=_pull_finished)

    geo = _load_geometry()
    kw = dict(
        width=geo.get("width", 1180), height=geo.get("height", 760),
        x=geo.get("x"), y=geo.get("y"),
        min_size=(960, 640),
        fullscreen=fullscreen and not geo,
        frameless=True, easy_drag=False,   # drag only via the topbar's app-region
        text_select=True,
        js_api=_Api(),
    )
    first = dict(html=waiting_html()) if boot else dict(url=url)
    try:
        window = webview.create_window(title, transparent=True, **first, **kw)
    except Exception:
        window = webview.create_window(
            title, background_color="#000000", **first, **kw)

    def _boot_then_load():
        def report(name, state):
            try:
                window.evaluate_js(f"window.ioStep && window.ioStep({json.dumps(name)}, {json.dumps(state)})")
            except Exception:
                pass
        if not boot_until_ready(boot, report, show_fail=_show_fail, retry=retry,
                                is_open=lambda: _WINDOW is not None,
                                on_retry=lambda: (launch.update(fail=None),
                                                  _js("window.ioRetrying && window.ioRetrying()"))):
            return
        window.load_url(url)

    def _apply_backdrop():  # pragma: no cover - Windows GUI
        """Win11 acrylic behind the (transparent) webview."""
        if os.name != "nt":
            return
        try:
            import ctypes

            native = getattr(window, "native", None)
            hwnd = int(getattr(native, "Handle", 0) or 0)
            if not hwnd:
                return
            dwm = ctypes.windll.dwmapi
            dark = ctypes.c_int(1)
            dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), 4)  # dark mode
            backdrop = ctypes.c_int(3)  # DWMSBT_TRANSIENTWINDOW (acrylic)
            r = dwm.DwmSetWindowAttribute(
                hwnd, 38, ctypes.byref(backdrop), 4)  # DWMWA_SYSTEMBACKDROP_TYPE
            state["acrylic"] = (r == 0)
        except Exception:
            pass

    global _WINDOW
    _WINDOW = window

    def _on_closing():
        global _WINDOW
        _save_geometry(window)
        _WINDOW = None

    window.events.shown += _apply_backdrop
    window.events.closing += _on_closing
    _start_webview(_boot_then_load if boot else None)
    _WINDOW = None
