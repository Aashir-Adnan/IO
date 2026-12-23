"""Local streaming STT: latency shape (the final pass reuses what a poll already
covered), noise suppression, and device choice. Pure compute: a fake engine
stands in for the Whisper model."""
import numpy as np

from io_assistant.transcribe import device
from io_assistant.transcribe.denoise import denoise
from io_assistant.transcribe.streaming import StreamSession

SR = 16_000


def pcm(seconds: float, amp: float = 0.1) -> bytes:
    rng = np.random.default_rng(0)
    return (rng.standard_normal(int(seconds * SR)) * amp * 32767).astype("<i2").tobytes()


class FakeEngine:
    def __init__(self, denoise=False):
        self.runs, self.seen = 0, []
        self.denoise = denoise

    def _run(self, audio):
        self.runs += 1
        self.seen.append(audio)
        return [(0.0, audio.size / SR, "hello there")]


def test_finish_reuses_the_last_poll_when_no_new_audio():
    eng = FakeEngine(); s = StreamSession(eng)
    s.feed(pcm(2.0)); assert s.poll() == "hello there"
    s.feed(pcm(0.1))                          # a hair of trailing audio
    assert s.finish() == "hello there" and eng.runs == 1


def test_finish_runs_the_model_when_audio_is_uncovered():
    eng = FakeEngine(); s = StreamSession(eng)
    s.feed(pcm(2.0)); s.poll()
    s.feed(pcm(1.5))                          # not yet seen by any poll
    s.finish()
    assert eng.runs == 2


def test_denoise_cuts_steady_noise_and_keeps_speech():
    rng = np.random.default_rng(1)
    t = np.arange(SR * 4) / SR
    x = (rng.standard_normal(t.size) * 0.03).astype("float32")
    burst = slice(SR * 2, SR * 3)
    x[burst] += (0.4 * np.sin(2 * np.pi * 300 * t[burst])).astype("float32")
    y = denoise(x)
    rms = lambda a: float(np.sqrt((a ** 2).mean()))
    assert rms(y[:SR]) < 0.5 * rms(x[:SR])                  # noise-only stretch: at least 6 dB down
    assert rms(y[burst]) > 0.8 * rms(x[burst])              # the loud part passes
    assert y.shape == x.shape


def test_session_feeds_the_model_denoised_audio_when_on():
    on, off = FakeEngine(denoise=True), FakeEngine(denoise=False)
    for eng in (on, off):
        s = StreamSession(eng); s.feed(pcm(3.0, amp=0.05)); s.poll()
    assert np.sqrt((on.seen[0] ** 2).mean()) < 0.6 * np.sqrt((off.seen[0] ** 2).mean())


def test_device_falls_back_to_cpu_without_cuda_libs(monkeypatch):
    monkeypatch.setattr(device, "_cuda_usable", lambda: False)
    assert device.pick() == ("cpu", "int8")
    monkeypatch.setattr(device, "_cuda_usable", lambda: True)
    assert device.pick() == ("cuda", "int8_float16")


def test_finish_skips_the_model_when_the_uncovered_audio_is_just_silence():
    eng = FakeEngine(); s = StreamSession(eng)
    s.feed(pcm(2.0)); s.poll()
    s.feed(pcm(1.2, amp=0.001))               # the pause before "end": nothing to transcribe
    assert s.finish() == "hello there" and eng.runs == 1
