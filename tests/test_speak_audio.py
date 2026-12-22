"""Deterministic audio post-processing for the voice studio (no model)."""
import io
import wave

import numpy as np
import pytest

from io_assistant.speak import audio


def _tone(seconds, rate=22050, amp=0.5):
    t = np.arange(int(seconds * rate)) / rate
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def test_wav_round_trip_keeps_rate_and_length():
    x = _tone(0.5)
    data = audio.to_wav(x, 22050)
    y, rate = audio.from_wav(data)
    assert rate == 22050 and len(y) == len(x)
    assert np.max(np.abs(x - y)) < 1e-3


def test_volume_scales_and_never_clips():
    x = _tone(0.1, amp=0.8)
    assert np.max(np.abs(audio.apply_volume(x, 0.5))) == pytest.approx(0.4, abs=0.01)
    loud = audio.apply_volume(x, 1.5)
    assert np.max(np.abs(loud)) <= 1.0


def test_pitch_changes_declared_rate_not_samples():
    assert audio.pitch_ratio(0) == 1.0
    assert audio.pitch_ratio(12) == pytest.approx(2.0)
    assert audio.pitch_ratio(-12) == pytest.approx(0.5)
    x = _tone(0.5)
    y, rate = audio.from_wav(audio.to_wav(x, 22050, pitch_ratio=audio.pitch_ratio(2)))
    assert rate == round(22050 * audio.pitch_ratio(2))
    assert len(y) == len(x)               # samples untouched: the shift is a resample


def test_assemble_inserts_gaps_as_silence():
    a, b = _tone(0.1), _tone(0.1)
    out = audio.assemble([a, b], 22050, [0.5])
    assert len(out) == len(a) + len(b) + int(0.5 * 22050)
    mid = out[len(a):len(a) + int(0.5 * 22050)]
    assert not mid.any()


def test_assemble_empty_is_a_short_silence():
    assert len(audio.assemble([], 22050, [])) > 0
