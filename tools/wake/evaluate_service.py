"""End-to-end evaluation through the real WakeService (detector + Whisper confirm):
python tools/wake/evaluate_service.py OUT MODELS_DIR   (MODELS_DIR holds faster-whisper-tiny.en)"""
import sys, tempfile, time
from pathlib import Path
import numpy as np
from io_assistant.config import load_config
from io_assistant.wake.service import WakeService
sys.path.insert(0, "tools/wake")
from train import canvas, load, rng  # noqa: E402

OUT, MODELS = sys.argv[1], sys.argv[2]
cfg = load_config("config.toml")
cfg.wake.models_dir = MODELS


class Src:
    def start(self, cb): self.cb = cb
    def stop(self): pass


def run(audio, quiet_lead=True):
    svc = WakeService(cfg, prefs_path=Path(tempfile.mkdtemp()) / "ui.json", source=Src(), threaded=False)
    wakes = []
    svc.subscribe(lambda e: wakes.append(e) if e["type"] == "wake" else None)
    svc.start()
    if quiet_lead:
        for _ in range(12):
            svc.process((rng.standard_normal(1280) * 20).astype(np.int16))
    for i in range(0, len(audio) - 1279, 1280):
        svc.process(audio[i:i + 1280])
    return len(wakes), svc.stats


def clips(name, held):
    return load(f"{OUT}/{name}/*.wav", held)


print("-- recall / false accepts of the whole chain on held-out synthetic voices")
for label, cs, snrs in (("Hey IO", clips("pos", True), [None, 25, 15, 10]), ("near-miss", clips("neg", True), [None, 25])):
    for snr in snrs:
        hit = 0
        for c in cs:
            x, _ = canvas(c, int(rng.integers(30000, 44000)), snr, 10 ** rng.uniform(-0.6, 0.2))
            hit += run(x)[0] > 0
        print(f"{label:10s} snr={snr}: {hit}/{len(cs)} = {hit/len(cs):.2f}", flush=True)

print("-- false wakes per hour on real read speech")
tot_h, tot_w, tot_t = 0.0, 0, 0
for f in ("test_clean", "test_other"):
    a = np.load(f"{OUT}/{f}.npy")
    t0 = time.time()
    # one continuous stream, like a mic left on
    svc = WakeService(cfg, prefs_path=Path(tempfile.mkdtemp()) / "ui.json", source=Src(), threaded=False)
    w = []
    svc.subscribe(lambda e: w.append(e) if e["type"] == "wake" else None)
    svc.start()
    for i in range(0, len(a) - 1279, 1280):
        svc.process(a[i:i + 1280])
    tot_h += len(a) / 16000 / 3600; tot_w += len(w); tot_t += svc.stats["triggers"]
    print(f, f"triggers={svc.stats['triggers']} confirmed={len(w)}", round(time.time() - t0), "s", flush=True)
print(f"false wakes/hour: {tot_w / tot_h:.2f}  (triggers/hour {tot_t / tot_h:.1f}; {tot_h:.2f} h of speech)")
