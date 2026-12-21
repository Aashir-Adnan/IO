"""Engine selection + the shared pipeline (speed, gaps, pitch, volume), with a
fake engine so CI never loads a model."""
import numpy as np
import pytest

from io_assistant.config import VoiceConfig
from io_assistant.speak import audio, engines
from io_assistant.speak.interface import Speaker, SpeakError
from io_assistant.speak.pipeline import PipelineSpeaker

RATE = 24000


class FakeEngine:
    name = "fake"

    def __init__(self, cfg):
        self.cfg = cfg
        self.calls = []

    def render(self, sentence, *, speed):
        self.calls.append((sentence, speed))
        n = int(RATE * 0.2 / speed)
        return np.full(n, 0.5, dtype=np.float32), RATE


def _speak(cfg, text="One. Two, three. Four!"):
    eng = FakeEngine(cfg)
    wav = PipelineSpeaker(eng, cfg).synthesize(text)
    return eng, *audio.from_wav(wav)


def test_pipeline_is_a_speaker():
    assert isinstance(PipelineSpeaker(FakeEngine(VoiceConfig()), VoiceConfig()), Speaker)


def test_sentences_are_rendered_separately_and_gapped():
    cfg = VoiceConfig(gap_sentence=0.3, gap_clause=0.1)
    eng, y, rate = _speak(cfg, "One. Two, three. Four!")
    assert [c[0] for c in eng.calls] == ["One.", "Two, three.", "Four!"]
    expect = 3 * int(RATE * 0.2) + 2 * int(RATE * 0.3)
    assert abs(len(y) - expect) < 4 and rate == RATE


def test_speed_goes_to_the_engine_and_changes_length():
    slow, y1, _ = _speak(VoiceConfig(speed=0.8, gap_sentence=0, gap_clause=0), "One.")
    fast, y2, _ = _speak(VoiceConfig(speed=1.6, gap_sentence=0, gap_clause=0), "One.")
    assert slow.calls[0][1] == pytest.approx(0.8) and fast.calls[0][1] == pytest.approx(1.6)
    assert len(y1) > len(y2)


def test_pitch_keeps_tempo_but_raises_rate():
    base, y0, r0 = _speak(VoiceConfig(gap_sentence=0, gap_clause=0), "One.")
    up, y1, r1 = _speak(VoiceConfig(pitch=3, gap_sentence=0, gap_clause=0), "One.")
    assert r1 > r0
    assert abs(len(y1) / r1 - len(y0) / r0) < 0.01     # same duration in seconds
    assert up.calls[0][1] < base.calls[0][1]            # engine slowed to compensate


def test_volume_applied():
    _, y, _ = _speak(VoiceConfig(volume=0.5, gap_sentence=0, gap_clause=0), "One.")
    assert np.max(np.abs(y)) == pytest.approx(0.25, abs=0.01)


def test_markdown_is_flattened_before_the_engine_sees_it():
    eng, *_ = _speak(VoiceConfig(), "**Dr. Smith** is here.")
    assert eng.calls[0][0] == "Doctor Smith is here."


def test_empty_text_is_silence_not_an_error():
    _, y, _ = _speak(VoiceConfig(), "   ")
    assert len(y) > 0 and not y.any()


def test_engine_registry_selects_by_config(monkeypatch):
    engines.register("fake", lambda cfg, shared: FakeEngine(cfg))
    sp = engines.build_speaker(VoiceConfig(engine="fake"), {})
    assert isinstance(sp, PipelineSpeaker) and sp.engine_name == "fake"
    with pytest.raises(SpeakError):
        engines.build_speaker(VoiceConfig(engine="piper").model_copy(update={"engine": "nope"}), {})


def test_default_engine_is_piper():
    assert VoiceConfig().engine == "piper"
