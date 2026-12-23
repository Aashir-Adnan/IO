"""Train the Hey-IO head: python tools/wake/train.py OUT  (see README.md)."""
import glob, os, pickle, sys, time
import numpy as np, soundfile as sf
from sklearn.neural_network import MLPClassifier
from io_assistant.wake.features import embed_clip, FRAME, EMBED_LAG, WINDOW
from io_assistant.wake.head import Head

HELD = {"af_sky", "am_puck", "bf_lily", "bm_lewis", "af_nicole", "am_michael"}
rng = np.random.default_rng(0)
OUT = sys.argv[1]
speech = np.load(f"{OUT}/train.npy")
mine = np.load(f"{OUT}/mine.npy") if os.path.exists(f"{OUT}/mine.npy") else None


def trim(x):
    idx = np.where(np.abs(x.astype(np.float32)) > 600)[0]
    return x[max(0, idx[0] - 1600):idx[-1] + 1600] if len(idx) else x


def canvas(clip, endpos, snr=None, gain=1.0):
    n_total = 48000
    c = np.zeros(n_total, np.float32)
    n = len(clip)
    st = max(0, endpos - n)
    c[st:st + n] = clip[:n_total - st].astype(np.float32) * gain
    if snr is not None:
        s = int(rng.integers(0, len(speech) - n_total))
        b = speech[s:s + n_total].astype(np.float32)
        pc = np.sqrt(np.mean(clip.astype(np.float32) ** 2)) + 1
        pb = np.sqrt(np.mean(b ** 2)) + 1
        c = c + b * (pc * gain / pb) * 10 ** (-snr / 20)
    else:
        c = c + rng.normal(0, 30, n_total)
    return np.clip(c, -32768, 32767).astype(np.int16), st + n


def windows(emb):
    return np.stack([emb[i:i + WINDOW].reshape(-1) for i in range(len(emb) - WINDOW + 1)])


def load(pat, held):
    out = []
    for f in sorted(glob.glob(pat)):
        b = os.path.basename(f)
        v = b.rsplit("_", 2)[0] if "/pos/" in f else b.rsplit("_", 1)[0]
        if (v in HELD) == held:
            c = trim(sf.read(f, dtype="int16")[0])
            if len(c) >= 4800 and np.abs(c).max() > 600:      # Kokoro sometimes emits nothing
                out.append(c)
    return out


def build(clips, label, reps, snrs):
    X, Y = [], []
    for c in clips:
        for _ in range(reps):
            snr = snrs[rng.integers(len(snrs))]
            x, end = canvas(c, int(rng.integers(30000, 44000)), snr, gain=10 ** rng.uniform(-0.6, 0.2))
            W = windows(embed_clip(x))
            ef = (end - EMBED_LAG) // FRAME
            for i in range(len(W)):
                d = i + WINDOW - 1 - ef
                if label and -1 <= d <= 3:
                    X.append(W[i]); Y.append(1)
                elif (not label) or d < -4 or d > 8:
                    X.append(W[i]); Y.append(0)
    return np.array(X, np.float32), np.array(Y)


def speech_windows(a, step=2):
    ch = a[:len(a) // 48000 * 48000].reshape(-1, 48000)
    return np.concatenate([windows(embed_clip(c))[::step] for c in ch])


if __name__ == "__main__":
    t = time.time()
    pos, neg = load(f"{OUT}/pos/*.wav", False), load(f"{OUT}/neg/*.wav", False)
    Xp, Yp = build(pos, True, 3, [None, 25, 15, 10])
    Xn, Yn = build(neg, False, 3, [None, 25, 15])
    Xs = speech_windows(speech)
    print("features", Xp.shape, Xn.shape, Xs.shape, round(time.time() - t), "s", flush=True)
    X = np.concatenate([Xp, Xn, Xs]); Y = np.concatenate([Yp, Yn, np.zeros(len(Xs), int)])
    clf = None
    for rnd in range(2):                    # round 2 adds hard negatives mined from fresh speech
        clf = MLPClassifier((64,), alpha=1e-3, max_iter=60, early_stopping=True,
                            random_state=rnd, batch_size=256).fit(X, Y)
        if mine is None or rnd == 1:
            break
        Xm = speech_windows(mine, step=1)
        hard = Xm[clf.predict_proba(Xm)[:, 1] > 0.3]
        print("mined hard negatives:", len(hard), flush=True)
        X = np.concatenate([X, np.repeat(hard, 3, axis=0)])
        Y = np.concatenate([Y, np.zeros(len(hard) * 3, int)])
    Head(clf.coefs_[0], clf.intercepts_[0], clf.coefs_[1], clf.intercepts_[1]).save(f"{OUT}/hey_io.npz")
    print("saved", f"{OUT}/hey_io.npz", round(time.time() - t), "s")
