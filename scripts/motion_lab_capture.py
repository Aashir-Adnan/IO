"""Drive the motion lab (frontend/lab/motion.html) in the same engine as IO's
window (PyQt6 Qt WebEngine = Chromium 140) to time transitions and capture
screenshot sequences.

    python3 -m http.server 8777 --bind 127.0.0.1 -d frontend &   # serve the lab
    uv run python scripts/motion_lab_capture.py [--perf] [--shots] [--theme orbit]

--perf  : every trigger in every theme at real speed; writes
          docs/design/motion/frame-timing.json (rAF deltas per transition).
--shots : slow-mo (x4) frame sequences of a view change and a mode change per
          theme into docs/design/motion/<theme>-*.png.
Opens a real (visible) window so the GPU path is the one IO uses. Lab tool
only; it touches no IO data and makes no network call besides localhost.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PyQt6.QtCore import QRect, Qt, QTimer, QUrl
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "design" / "motion"
BASE = "http://127.0.0.1:8777/lab/motion.html"
VIEW: list = []
THEMES = ["orbit", "liquid", "depth", "instrument", "breath", "kinetic"]
ACTS = ["view:convo", "mode:thinking", "mode:speaking", "mode:standby", "view:library", "view:memory",
        "list", "panel", "panel", "modal", "modal", "view:home", "mode:listening", "mode:thinking",
        "mode:researching", "mode:speaking", "mode:standby"]


class Runner:
    def __init__(self, view: QWebEngineView, steps):
        self.view, self.steps, self.result = view, steps, None

    def start(self):
        self._next(None)

    def _next(self, value):
        try:
            op = self.steps.send(value)
        except StopIteration:
            QApplication.quit()
            return
        kind, arg = op
        if kind == "wait":
            QTimer.singleShot(int(arg), lambda: self._next(None))
        elif kind == "js":
            self.view.page().runJavaScript(arg, lambda v: self._next(v))
        elif kind == "load":
            def done(ok):
                self.view.loadFinished.disconnect(done)
                QTimer.singleShot(2500, lambda: self._next(ok))
            self.view.loadFinished.connect(done)
            self.view.load(QUrl(arg))
        elif kind == "grab":
            name, rect = arg
            img = self.view.grab(QRect(*rect))
            img.save(str(OUT / name))
            self._next(None)


def until_idle():
    """Yield steps that wait for the lab's action queue to drain."""
    yield ("js", "window.__idle = false; motionDemo.done().then(() => { window.__idle = true; }); 0")
    while True:
        yield ("wait", 40)
        idle = yield ("js", "window.__idle")
        if idle:
            return


def perf(themes):
    results = {}
    for t in themes:
        yield ("load", f"{BASE}?theme={t}")
        yield ("js", "window.__motionLog = []; 0")
        for a in ACTS:
            yield ("js", f"motionDemo.act({a!r}); 0")
            yield from until_idle()
            yield ("wait", 450 if a.startswith("mode") else 150)
        log = yield ("js", "JSON.stringify(window.__motionLog)")
        results[t] = json.loads(log)
        print(t, len(results[t]), "transitions", flush=True)
    (OUT / "frame-timing.json").write_text(json.dumps(results, indent=1))


def shots(themes):
    for t in themes:
        yield ("load", f"{BASE}?theme={t}")
        print("window", VIEW[0].width(), VIEW[0].height(), flush=True)
        r = yield ("js", "(() => { const b = document.getElementById('io').getBoundingClientRect();"
                         " return [b.left, b.top, b.width, b.height].map(Math.round); })()")
        rect = tuple(r)
        yield ("js", "document.getElementById('slowBtn').click(); 0")   # x4: frames land mid-flight
        # view change home -> conversation: 4 frames
        yield ("grab", (f"{t}-view-0.png", rect))
        yield ("js", "motionDemo.act('view:convo'); 0")
        for i in (1, 2, 3):                      # 0.55 / 1.1 / 1.65 s of a x4 flight = 0.14 / 0.28 / 0.41 s real
            yield ("wait", 550)
            yield ("grab", (f"{t}-view-{i}.png", rect))
        yield from until_idle()
        yield ("grab", (f"{t}-view-4.png", rect))
        # back home, then the state sequence on the home screen
        yield ("js", "document.getElementById('slowBtn').click(); motionDemo.act('view:home'); 0")   # back to x1
        yield from until_idle()
        for m in ("listening", "thinking", "researching", "speaking"):
            yield ("js", f"motionDemo.act('mode:{m}'); 0")
            yield from until_idle()
            yield ("wait", 500)                  # loops and glows settle into the state
            yield ("grab", (f"{t}-mode-{m}.png", rect))
        yield ("js", "motionDemo.act('mode:standby'); motionDemo.act('panel'); 0")
        yield from until_idle()
        yield ("wait", 300)
        yield ("grab", (f"{t}-panel.png", rect))
        print(t, "shots done", flush=True)


TAG = "app"
APP = "http://127.0.0.1:8779/app/"   # the app (e.g. this checkout's frontend proxied to a running IO)
MEASURE = """
window.__frames = (label, ms) => new Promise(res => {
  const d = []; let last = performance.now(); const t0 = last;
  const tick = now => { d.push(now - last); last = now; if (now - t0 < ms) requestAnimationFrame(tick);
    else { const avg = d.reduce((a, b) => a + b, 0) / d.length;
      (window.__appLog ||= []).push({ label, frames: d.length, fps: Math.round(1000 / avg),
        worst: Math.round(Math.max(...d)), jank: d.filter(x => x > 25).length }); res(); } };
  requestAnimationFrame(tick);
}); 0
"""


def app_pass():
    """The real app (Kinetic motion): view changes, the Account panel and the
    status word, timed per frame (docs/design/motion/<tag>-frame-timing.json).
    Screenshots show the user's real data, so they go to the gitignored
    docs/design/motion/app-local/ and are never committed."""
    yield ("load", APP)
    (OUT / "app-local").mkdir(exist_ok=True)
    r = yield ("js", "(() => { const b = document.getElementById('win').getBoundingClientRect();"
                     " return [b.left, b.top, b.width, b.height].map(Math.round); })()")
    rect = tuple(r)
    yield ("js", MEASURE)
    for v in ("conversation", "library", "records", "standby", "conversation", "standby"):
        yield ("js", f"window.__p = false; __frames('view → {v}', 1200).then(() => window.__p = true); __ctx.goto('{v}'); 0")
        yield ("wait", 250)
        if v in ("conversation", "standby") and not hasattr(app_pass, v):
            setattr(app_pass, v, 1)
            yield ("grab", (f"app-local/{TAG}-{v}-entering.png", rect))
        while not (yield ("js", "window.__p")):
            yield ("wait", 100)
        yield ("grab", (f"app-local/{TAG}-{v}.png", rect))
    # the Account panel
    yield ("js", "window.__p = false; __frames('Account panel open', 800).then(() => window.__p = true); document.getElementById('account').click(); 0")
    yield ("wait", 200)
    yield ("grab", (f"app-local/{TAG}-panel-opening.png", rect))
    while not (yield ("js", "window.__p")):
        yield ("wait", 100)
    yield ("grab", (f"app-local/{TAG}-panel.png", rect))
    yield ("js", "window.__p = false; __frames('Account panel close', 600).then(() => window.__p = true); document.getElementById('account').click(); 0")
    while not (yield ("js", "window.__p")):
        yield ("wait", 100)
    # the status word while thinking (conversation), set as a turn stage would
    yield ("js", "__ctx.goto('conversation'); 0")
    yield ("wait", 1200)
    yield ("js", "window.__p = false; __frames('status word: thinking', 1500).then(() => window.__p = true);"
                 " document.getElementById('win').dataset.persona = 'thinking'; __ctx._composer.setBusy(true); __ctx._composer.setStatus('Thinking'); 0")
    yield ("wait", 700)
    yield ("grab", (f"app-local/{TAG}-thinking.png", rect))
    while not (yield ("js", "window.__p")):
        yield ("wait", 100)
    yield ("js", "__ctx._composer.setBusy(false); document.getElementById('win').dataset.persona = 'standby'; __ctx.goto('standby'); 0")
    log = yield ("js", "JSON.stringify(window.__appLog)")
    (OUT / f"{TAG}-frame-timing.json").write_text(json.dumps(json.loads(log), indent=1))
    for row in json.loads(log):
        print(row, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--perf", action="store_true")
    ap.add_argument("--shots", action="store_true")
    ap.add_argument("--app", action="store_true", help="time + capture the real app at APP")
    ap.add_argument("--app-url", help="override APP (e.g. http://127.0.0.1:8765/app/ for a baseline)")
    ap.add_argument("--tag", default="app", help="file prefix for --app output")
    ap.add_argument("--theme", action="append")
    a = ap.parse_args()
    themes = a.theme or THEMES
    global APP, TAG
    APP = a.app_url or APP
    TAG = a.tag
    OUT.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)
    view = QWebEngineView()
    # a dialog-type window floats under tiling compositors, so it keeps 1400×900
    view.setWindowFlag(Qt.WindowType.Dialog)
    view.setFixedSize(1400, 900)
    view.show()
    VIEW.append(view)

    def steps():
        if a.perf:
            yield from perf(themes)
        if a.shots:
            yield from shots(themes)
        if a.app:
            yield from app_pass()

    Runner(view, steps()).start()
    app.exec()


if __name__ == "__main__":
    main()
