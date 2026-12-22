"""Real Kokoro model (opt-in: IO_VOICE_TESTS=1): the audio really says all of the
text. Every preset line and the voice sample, for each of the four voices, is
synthesised and transcribed back with Whisper (tiny.en); the transcript must match
the text and end with its last words. Downloads ~165 MB the first time unless
IO_KOKORO_DIR points at an existing download (and Whisper tiny.en once)."""
import difflib
import os
import re

import numpy as np
import pytest

from io_assistant.config import VoiceConfig
from io_assistant.speak import audio, engines
from io_assistant.speak.kokoro_assets import KokoroAssets
from io_assistant.speak.speech_text import prep_for_speech
from io_assistant.speak.studio import PRESETS, SAMPLE_TEXT, VOICE_IDS

pytestmark = [pytest.mark.voice,
              pytest.mark.skipif(os.environ.get("IO_VOICE_TESTS") != "1", reason="opt-in")]

TEXTS = [*PRESETS, ("Sample", SAMPLE_TEXT)]


def _words(s: str) -> list[str]:
    s = s.lower().replace("%", " percent").replace("$", " dollars ")
    return re.findall(r"[a-z0-9']+", re.sub(r"(\d),(\d)", r"\1\2", s))


@pytest.fixture(scope="module")
def kdir(tmp_path_factory):
    d = os.environ.get("IO_KOKORO_DIR") or str(tmp_path_factory.mktemp("kokoro"))
    a = KokoroAssets(d)
    if not a.ready():
        a.download(lambda *x: None)
    return d


@pytest.fixture(scope="module")
def whisper():
    from faster_whisper import WhisperModel

    return WhisperModel("tiny.en", device="cpu", compute_type="int8")


@pytest.fixture(scope="module")
def shared():
    return {}


def _check(kdir, shared, whisper, tmp_path, voice, speed, name, text):
    cfg = VoiceConfig(kokoro_voice=voice, speed=speed, kokoro_dir=kdir)
    wav = engines.build_speaker(cfg, shared).synthesize(text)
    x, rate = audio.from_wav(wav)
    assert np.isfinite(x).all() and np.max(np.abs(x)) > 0.05
    ref = prep_for_speech(text)
    expected_min = len(_words(ref)) * 0.12 / speed              # ~8 words a second is the fastest it can be said
    assert len(x) / rate > expected_min, f"{voice} {name}: only {len(x) / rate:.1f}s of audio"
    f = tmp_path / "t.wav"
    f.write_bytes(wav)
    segs, _ = whisper.transcribe(str(f), language="en")
    heard = " ".join(s.text for s in segs)
    ratio = difflib.SequenceMatcher(None, _words(ref), _words(heard)).ratio()
    floor = 0.6 if name == "Names & numbers" else 0.75           # Whisper formats numbers its own way
    assert ratio >= floor, f"{voice} {name} x{speed}: heard {heard!r}"
    if name != "Names & numbers":
        assert _words(heard)[-2:] == _words(ref)[-2:], f"{voice} {name} x{speed} ends early: {heard[-60:]!r}"


@pytest.mark.parametrize("voice", VOICE_IDS)
@pytest.mark.parametrize("name,text", TEXTS)
def test_every_voice_reads_every_preset_and_the_sample_to_the_end(kdir, shared, whisper, tmp_path, voice, name, text):
    _check(kdir, shared, whisper, tmp_path, voice, 1.0, name, text)


@pytest.mark.parametrize("voice", VOICE_IDS)
@pytest.mark.parametrize("speed", [0.7, 1.5])
def test_the_long_paragraph_survives_the_speed_extremes(kdir, shared, whisper, tmp_path, voice, speed):
    name, text = PRESETS[1]
    _check(kdir, shared, whisper, tmp_path, voice, speed, name, text)
