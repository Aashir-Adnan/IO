"""Streaming evaluation with the production detector: recall on held-out voices,
false accepts per hour on real speech. python tools/wake/evaluate.py OUT [thr...]"""
import sys, time
import numpy as np
from io_assistant.wake.detector import WakeDetector
from io_assistant.wake.head import load_head
sys.path.insert(0, "tools/wake")
from train import HELD, canvas, load, rng  # noqa: E402

OUT = sys.argv[1]
thrs = [float(x) for x in sys.argv[2:]] or [0.5, 0.7, 0.9, 0.95]
head = load_head(f"{OUT}/hey_io.npz")


def peak(x, gate):
    d = WakeDetector(head, threshold=2.0, gate=gate)       # never fires; we read scores
    best = 0.0
    for i in range(0, len(x) - 1279, 1280):
        before = d.processed
        d.feed_frame(x[i:i + 1280])
        if d.processed > before:
            best = max(best, head.score(d._stream.window()))
    return best


for name, clips, snrs in (("held-out Hey IO", load(f"{OUT}/pos/*.wav", True), [None, 25, 15, 10]),
                          ("near-miss phrases", load(f"{OUT}/neg/*.wav", True), [None, 25])):
    for snr in snrs:
        sc = np.array([peak(canvas(c, int(rng.integers(30000, 44000)), snr, 10 ** rng.uniform(-0.6, 0.2))[0], False)
                       for c in clips])
        print(f"{name:20s} snr={snr}: " + "  ".join(f">={t}: {(sc >= t).mean():.2f}" for t in thrs), flush=True)

hours = 0.0
counts = {t: 0 for t in thrs}
for f in ("test_clean", "test_other"):
    a = np.load(f"{OUT}/{f}.npy")
    hours += len(a) / 16000 / 3600
    d = WakeDetector(head, threshold=min(thrs), gate=True)
    cool, t0 = 0, time.time()
    scores = []
    for i in range(0, len(a) - 1279, 1280):
        before = d.processed
        d.feed_frame(a[i:i + 1280])
        scores.append(head.score(d._stream.window()) if d.processed > before else 0.0)
    s = np.array(scores)
    for t in thrs:
        last = -99
        for i in np.where(s >= t)[0]:
            if i - last > 25:
                counts[t] += 1
            last = i
    print(f, "done", round(time.time() - t0), "s", flush=True)
print("false accepts per hour of read speech:", {t: round(c / hours, 2) for t, c in counts.items()}, "hours", round(hours, 2))
