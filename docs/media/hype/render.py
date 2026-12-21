"""Render scene.html to PNG frames on a virtual clock (deterministic, any speed).

    QT_QPA_PLATFORM=offscreen .venv/bin/python docs/media/hype/render.py \
        --rec <dir from record_app.py> --out <frames dir> [--start 0 --end 600 --every 1]

Serves the repo root and the recording on 127.0.0.1 only, and receives each
frame back as a PNG POST from the page (no screen grab: grabbing a GPU-backed
view crashes headless). Uses the PyQt6 WebEngine IO already depends on on
Linux; WebGL runs on SwiftShader, so no GPU or display is needed. No network."""
from __future__ import annotations

import argparse
import functools
import http.server
import os
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QSize, QTimer, QUrl
from PyQt6.QtWidgets import QApplication
from PyQt6.QtWebEngineWidgets import QWebEngineView

ROOT = Path(__file__).resolve().parents[3]
FPS = 30


class Handler(http.server.SimpleHTTPRequestHandler):
    rec_dir: Path = Path(".")
    out_dir: Path = Path(".")

    def do_POST(self):
        name = self.path.rsplit("/", 1)[-1]
        if not self.path.startswith("/frame/") or not name.replace(".", "").isalnum():
            self.send_error(404); return
        body = self.rfile.read(int(self.headers["Content-Length"]))
        (self.out_dir / name).write_bytes(body)
        self.send_response(204); self.end_headers()

    def translate_path(self, path):
        p = path.split("?", 1)[0]
        if p.startswith("/rec/"):
            return str(self.rec_dir / p[len("/rec/"):])
        return super().translate_path(path)

    def log_message(self, *a):
        pass


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--end", type=int, default=20 * FPS)
    ap.add_argument("--every", type=int, default=1)
    ap.add_argument("--variant", default="gargantua")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)

    Handler.rec_dir = Path(a.rec).resolve()
    Handler.out_dir = out.resolve()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0),
                                          functools.partial(Handler, directory=str(ROOT)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/docs/media/hype/scene.html?rec=/rec&variant={a.variant}"

    app = QApplication(["io-hype-render"])
    v = QWebEngineView(); v.resize(QSize(1920, 1080)); v.load(QUrl(url)); v.show()
    frames = list(range(a.start, a.end, a.every))
    t0 = time.monotonic()

    def poll(expr, then):
        def cb(val):
            if val:
                then()
            else:
                QTimer.singleShot(15, lambda: poll(expr, then))
        v.page().runJavaScript(expr, cb)

    def step(i=0):
        if i >= len(frames):
            print(f"rendered {len(frames)} frames in {time.monotonic() - t0:.0f}s")
            app.quit(); return
        n = frames[i]
        v.page().runJavaScript(
            f"window.__done=false; __step({n * 1000 / FPS}, 'h{n:05d}.png')"
            ".then(()=>window.__done=true, (e)=>{window.__done=true; console.error(e)})")
        poll("window.__done === true", lambda: step(i + 1))

    def start():
        v.page().runJavaScript("window.__webgl", lambda ok: print("webgl:", ok))
        step()
    poll("window.__ready === true", start)
    app.exec()
    srv.shutdown()


if __name__ == "__main__":
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--enable-unsafe-swiftshader --ignore-gpu-blocklist")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    main()
