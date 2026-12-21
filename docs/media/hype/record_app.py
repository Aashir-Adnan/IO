"""Record the live app in an offscreen QtWebEngine view: PNG frames + timestamps.

    QT_QPA_PLATFORM=offscreen QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu \
      .venv/bin/python docs/media/hype/record_app.py http://127.0.0.1:8776/app/ rec 1440 1040 16 \
      "What's on my plate this week?"

Point it at a throwaway IO (its own database, a fake HOME with a demo
widgets.json, [updates] enabled = false) so nothing personal is on screen.
After 2.6 s it types the question into the ask bar and submits it. Writes
rec/f00000.png… and rec/frames.json ([path, seconds]); docs/media/demo.webp
and scene.html's app shots are made from that.
"""
import json, sys, time, os
from PyQt6.QtCore import QUrl, QTimer, QSize
from PyQt6.QtWidgets import QApplication
from PyQt6.QtWebEngineWidgets import QWebEngineView
url, outdir, w, h, total = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), float(sys.argv[5])
question = sys.argv[6]
os.makedirs(outdir, exist_ok=True)
app = QApplication(sys.argv[:1])
v = QWebEngineView(); v.resize(QSize(w, h)); v.load(QUrl(url)); v.show()
t0 = None; frames = []
TYPE = """
(() => { const q = %s; const i = document.querySelector('.askbar-in'); const f = document.querySelector('.askbar');
  i.focus(); let n = 0; const tick = () => { n++; i.value = q.slice(0, n); i.dispatchEvent(new Event('input', {bubbles:true}));
  if (n < q.length) setTimeout(tick, 55); else setTimeout(() => f.requestSubmit(), 450); }; tick(); })();
""" % json.dumps(question)
def start():
    global t0
    t0 = time.monotonic(); grab()
    QTimer.singleShot(2600, lambda: v.page().runJavaScript(TYPE))
def grab():
    t = time.monotonic() - t0
    p = f"{outdir}/f{len(frames):05d}.png"; v.grab().save(p); frames.append((p, t))
    if t < total: QTimer.singleShot(0, grab)
    else:
        json.dump(frames, open(f"{outdir}/frames.json", "w")); app.quit()
QTimer.singleShot(2500, start)   # let the page settle
app.exec()
