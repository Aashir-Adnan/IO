"""Wake word: phrase table, streaming features, energy gate, hits. Pure compute —
no audio device, no files beyond the vendored models, no network."""
import numpy as np
import pytest

from io_assistant.wake import features as F
from io_assistant.wake.detector import WakeDetector
from io_assistant.wake.head import Head
from io_assistant.wake.phrases import confirms, strip_wake

rng = np.random.default_rng(1)


def noise(n, amp=3000):
    return (rng.standard_normal(n) * amp).astype(np.int16)


class StubHead:
    """Fires whenever the newest embedding window is not the all-silence one."""
    def __init__(self, value=0.9):
        self.value, self.calls = value, 0

    def score(self, window):
        self.calls += 1
        return self.value


# ---- phrase table ----------------------------------------------------------
@pytest.mark.parametrize("t", [
    "Hey IO.", "hey, io", "Hey, I.O.", "hey eye oh", "Hey, I. O.", "hey i o", "Hey, I-O.", "hey, eye-oh", "Hey IO!", "hi io",
    "and then hey io", "Hey IO. Hey IO.",
])
def test_confirms_the_phrase(t):
    assert confirms(t)


@pytest.mark.parametrize("t", [
    "", "Hey IO. Gentlemen.", "hey joe", "I owe you", "she hardly knew her",
    "hey you there", "Ohio is a state", "hey, iota", "hey, I owe", "hi, I know", "hey, I. O. U.", "I O U", "hey, I own it", "hey, Joe",
])
def test_rejects_other_speech(t):
    assert not confirms(t)


def test_strip_wake_prefix():
    assert strip_wake("Hey IO, pull up my work folder") == "pull up my work folder"
    assert strip_wake("hey i.o. open the downloads folder") == "open the downloads folder"
    assert strip_wake("pull up my work folder") == "pull up my work folder"
    assert strip_wake("Hey IO") == ""
    assert strip_wake("Hey, I. O., open the Work folder") == "open the Work folder"
    assert strip_wake("hey eye oh pull up my clients folder") == "pull up my clients folder"


# ---- features --------------------------------------------------------------
def test_stream_embeddings_are_finite_and_repeatable():
    x = noise(16000 * 3)
    fs1, fs2 = F.FeatureStream(), F.FeatureStream()
    a = [fs1.feed(x[i:i + F.FRAME]) for i in range(0, len(x) - F.FRAME + 1, F.FRAME)]
    b = [fs2.feed(x[i:i + F.FRAME]) for i in range(0, len(x) - F.FRAME + 1, F.FRAME)]
    assert np.isfinite(np.stack(a)).all() and a[0].shape == (F.EMBED_DIM,)
    assert np.array_equal(np.stack(a), np.stack(b))
    assert F.embed_clip(x).shape[1] == F.EMBED_DIM


def test_stream_wants_whole_frames():
    with pytest.raises(ValueError):
        F.FeatureStream().feed(np.zeros(100, np.int16))


def test_head_scores_between_zero_and_one():
    h = Head(np.zeros((1536, 4)), np.zeros(4), np.zeros(4), [0.0])
    assert h.score(np.ones(1536)) == pytest.approx(0.5)


# ---- gate and hits ---------------------------------------------------------
def test_quiet_room_runs_no_models():
    h = StubHead()
    d = WakeDetector(h)
    for _ in range(200):                      # 16 s of near-silence
        assert d.feed_frame(noise(F.FRAME, amp=5)) is None
    assert d.processed == 0 and h.calls == 0


def test_steady_room_hum_never_opens_the_gate_but_speech_over_it_does():
    h = StubHead()
    d = WakeDetector(h)
    for _ in range(300):                      # a laptop mic's constant hiss, ~170 rms
        d.feed_frame(noise(F.FRAME, amp=170))
    assert d.processed < 20                   # the floor learned it; nearly nothing ran
    for _ in range(6):
        d.feed_frame(noise(F.FRAME, amp=3000))
    assert d.processed >= 6


def test_speech_replays_context_then_hits_once():
    h = StubHead()
    d = WakeDetector(h, threshold=0.5)
    for _ in range(60):
        d.feed_frame(noise(F.FRAME, amp=5))
    hits = [d.feed_frame(noise(F.FRAME, amp=4000)) for _ in range(10)]
    assert d.processed >= 10 + 10             # replayed context + the loud frames
    got = [x for x in hits if x]
    assert len(got) == 1 and got[0].score == pytest.approx(0.9)   # refractory holds the rest


def test_below_threshold_never_hits():
    d = WakeDetector(StubHead(0.2), threshold=0.5)
    assert not any(d.feed_frame(noise(F.FRAME)) for _ in range(40))


def test_feed_accepts_any_chunk_length():
    d = WakeDetector(StubHead(), threshold=0.5)
    out = []
    for _ in range(30):
        out += d.feed(noise(1000))
    assert d.frame == 30000 // F.FRAME


def test_reset_forgets_context():
    d = WakeDetector(StubHead())
    for _ in range(30):
        d.feed_frame(noise(F.FRAME))
    d.reset()
    assert d.feed_frame(noise(F.FRAME, amp=5)) is None
