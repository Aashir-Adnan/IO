"""The shared pipeline (speed, gaps, volume, chunking, coverage) with a fake
engine so CI never loads a model. The core guarantee: every word of the input
is handed to the engine and ends up in the audio — nothing is silently cut."""
import re

import numpy as np
import pytest

from io_assistant.config import VoiceConfig
from io_assistant.speak import audio, engines
from io_assistant.speak.interface import Speaker, SpeakError
from io_assistant.speak.pipeline import GAP_CLAUSE, GAP_SENTENCE, PipelineSpeaker
from io_assistant.speak.speech_text import prep_for_speech

RATE = 24000


class FakeEngine:
    name = "fake"

    def __init__(self):
        self.calls = []

    def render(self, sentence, *, speed):
        self.calls.append((sentence, speed))
        n = int(RATE * 0.02 * max(1, len(sentence.split())) / speed)    # duration follows the text
        return np.full(n, 0.5, dtype=np.float32), RATE


def _speak(cfg, text):
    eng = FakeEngine()
    wav = PipelineSpeaker(eng, cfg).synthesize(text)
    return eng, *audio.from_wav(wav)


def _words(s):
    return re.findall(r"[A-Za-z0-9']+", s.lower())


def test_pipeline_is_a_speaker():
    assert isinstance(PipelineSpeaker(FakeEngine(), VoiceConfig()), Speaker)


def test_gaps_are_fixed_internal_constants():
    assert GAP_SENTENCE > GAP_CLAUSE > 0
    cfg = VoiceConfig()
    assert not hasattr(cfg, "gap_sentence")


def test_sentences_are_rendered_and_gapped():
    eng, y, rate = _speak(VoiceConfig(), "This is the first sentence here. And this is the second one, quite plainly. Then there is a third sentence!")
    assert len(eng.calls) == 3
    text_samples = sum(int(RATE * 0.02 * len(c[0].split())) for c in eng.calls)
    gaps = sum(GAP_SENTENCE if c[0].endswith((".", "!", "?")) else GAP_CLAUSE for c in eng.calls[:-1])
    assert abs(len(y) - (text_samples + int(gaps * RATE))) < 8 * RATE * 0.01 and rate == RATE


def test_speed_goes_to_the_engine_and_changes_length():
    slow, y1, _ = _speak(VoiceConfig(speed=0.8), "A short sentence of several words.")
    fast, y2, _ = _speak(VoiceConfig(speed=1.5), "A short sentence of several words.")
    assert slow.calls[0][1] == pytest.approx(0.8) and fast.calls[0][1] == pytest.approx(1.5)
    assert len(y1) > len(y2)


def test_volume_applied():
    _, y, _ = _speak(VoiceConfig(volume=0.5), "A short sentence of several words.")
    assert np.max(np.abs(y)) == pytest.approx(0.25, abs=0.01)


def test_markdown_is_flattened_before_the_engine_sees_it():
    eng, *_ = _speak(VoiceConfig(), "**Dr. Smith** is here today with the whole team.")
    assert eng.calls[0][0].startswith("Doctor Smith")


def test_empty_text_is_silence_not_an_error():
    _, y, _ = _speak(VoiceConfig(), "   ")
    assert len(y) > 0 and not y.any()


TRICKY = [
    "Here is how the week looks. On Monday you have the planning call in the morning and a dentist appointment after lunch. Tuesday is mostly clear, which is a good moment to finish the report, although Priya asked whether you could look over her slides before Wednesday, when the whole team meets at ten. Thursday and Friday are quiet, and I have not found anything that needs you urgently.",
    "Doctor Rivera moved your appointment to Thursday at 14:30. The invoice from Marlowe & Sons is $1,250, due on the 3rd, and Q3 is up 12 percent.",
    "Wait... what? Really?! Yes... fine.",
    "It costs 3.5 dollars. Version 2.0.1 is out. See https://example.com/a.b for notes.",
    "Line one\nLine two\n\nLine three without a stop",
    "- Buy milk\n- Call the dentist\n- Send the invoice",
    "No punctuation at all just a long run of words that keeps going " * 12,           # > 700 chars, no stop
    "One; two; three; " + "word " * 80 + "end.",
    "Hi. Ok. Yes. No. Sure thing. Done.",
    "longword " * 60 + "tail",
]


@pytest.mark.parametrize("text", TRICKY)
def test_every_word_reaches_the_engine_and_the_audio(text):
    eng, y, rate = _speak(VoiceConfig(), text)
    sent = _words(" ".join(c[0] for c in eng.calls))
    assert sent == _words(prep_for_speech(text))            # nothing dropped, nothing reordered
    assert all(len(c[0]) <= 320 for c in eng.calls)         # every chunk fits the model's window
    words = len(sent)
    assert len(y) / rate >= words * 0.02 * 0.9              # the audio is as long as all the words need


def test_stream_chunks_concatenate_to_the_whole():
    text = TRICKY[0]
    cfg = VoiceConfig()
    sp = PipelineSpeaker(FakeEngine(), cfg)
    chunks = [audio.from_wav(w)[0] for w in sp.stream(text)]
    whole, _ = audio.from_wav(PipelineSpeaker(FakeEngine(), cfg).synthesize(text))
    assert len(chunks) > 3
    assert np.allclose(np.concatenate(chunks), whole, atol=1e-3)


def test_first_stream_chunk_is_only_the_first_sentence():
    eng = FakeEngine()
    it = PipelineSpeaker(eng, VoiceConfig()).stream(TRICKY[0])
    next(it)
    assert len(eng.calls) == 1 and eng.calls[0][0].startswith("Here is how the week looks")


def test_registry_builds_the_kokoro_speaker_and_nothing_else():
    assert engines.available() == ["kokoro"]
    with pytest.raises(SpeakError):
        engines.build_speaker(VoiceConfig(), {}, engine="piper")
