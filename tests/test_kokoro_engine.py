"""KokoroEngine never returns silence for text. The fp16 model can output NaN for
some token-length/voice combinations (a whole sentence — or the whole reply —
vanished). The engine detects it, retries, splits the chunk, and as a last
resort raises; it never hands back empty audio."""
import numpy as np
import pytest

from io_assistant.config import VoiceConfig
from io_assistant.speak.interface import SpeakError
from io_assistant.speak.kokoro import KokoroEngine
from io_assistant.speak.pipeline import PipelineSpeaker


class StubAssets:
    def ready(self):
        return True

    def voice_style(self, v):
        return np.zeros((510, 1, 256), dtype=np.float32)


class FakeKokoro:
    def __init__(self, bad):
        self.bad, self.calls = bad, []

    def create(self, text, voice, speed, lang):
        self.calls.append((text, speed))
        if self.bad(text, speed):
            return np.full(2400, np.nan, dtype=np.float32), 24000       # what fp16 does
        return np.full(len(text) * 50, 0.1, dtype=np.float32), 24000


def _engine(bad):
    fake = FakeKokoro(bad)
    eng = KokoroEngine(VoiceConfig(), {"model": fake})
    eng._assets = StubAssets()
    return eng, fake


def test_good_audio_passes_straight_through():
    eng, fake = _engine(lambda t, s: False)
    x, rate = eng.render("Hello there my friend.", speed=1.0)
    assert len(x) == len("Hello there my friend.") * 50 and rate == 24000 and len(fake.calls) == 1


def test_nan_is_retried_at_a_nudged_speed():
    eng, fake = _engine(lambda t, s: s == 1.0)
    x, _ = eng.render("Hello there my friend.", speed=1.0)
    assert np.isfinite(x).all() and len(x) > 0 and len(fake.calls) == 2 and fake.calls[1][1] != 1.0


def test_a_chunk_that_always_fails_is_split_and_every_word_is_still_spoken():
    text = "I looked through your calendar and nothing is clashing today so you can take your time"
    eng, fake = _engine(lambda t, s: len(t.split()) > 8)               # only short pieces work
    x, _ = eng.render(text, speed=1.0)
    assert np.isfinite(x).all() and len(x) > 0
    spoken = " ".join(t for t, _ in fake.calls if len(t.split()) <= 8)
    assert spoken.split() == text.split()                              # nothing lost, in order


def test_if_nothing_works_it_raises_instead_of_going_silent():
    eng, _ = _engine(lambda t, s: True)
    with pytest.raises(SpeakError, match="no audio"):
        eng.render("Hello there my friend.", speed=1.0)


def test_empty_audio_counts_as_bad():
    class Empty(FakeKokoro):
        def create(self, text, voice, speed, lang):
            return np.zeros(0, dtype=np.float32), 24000

    eng = KokoroEngine(VoiceConfig(), {"model": Empty(lambda *a: False)})
    eng._assets = StubAssets()
    with pytest.raises(SpeakError, match="no audio"):
        eng.render("Hello there my friend.", speed=1.0)


def test_the_pipeline_refuses_an_engine_that_returns_nothing_for_words():
    class Mute:
        def render(self, s, *, speed):
            return np.zeros(0, dtype=np.float32), 24000

    with pytest.raises(SpeakError, match="no audio"):
        PipelineSpeaker(Mute(), VoiceConfig()).synthesize("This sentence has words in it.")
