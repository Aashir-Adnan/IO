"""Server-side validation of the voice studio's settings (ranges in Python):
one engine (Kokoro), two voices, speed and volume."""
import pytest

from io_assistant.config import VoiceConfig
from io_assistant.speak import studio


def test_exactly_two_voices_both_female():
    assert len(studio.VOICES) == 2
    assert [v.id for v in studio.VOICES] == ["af_heart", "bf_emma"]
    assert all(v.gender == "female" for v in studio.VOICES)
    assert studio.VOICES[0].id == "af_heart"                     # IO's default voice
    assert all(v.name and v.blurb for v in studio.VOICES)


def test_only_voice_speed_volume_are_settings():
    assert {s.key for s in studio.SPECS} == {"kokoro_voice", "speed", "volume"}


def test_defaults_are_valid_and_match_the_config():
    d = studio.defaults()
    assert studio.validate(d) == d
    cfg = VoiceConfig()
    for k, v in d.items():
        assert getattr(cfg, k) == v


@pytest.mark.parametrize("key", ["engine", "pitch", "gap_sentence", "gap_clause", "noise_scale",
                                 "noise_w_scale", "kokoro_mix", "kokoro_voice_b", "tts_voice", "nope"])
def test_removed_and_unknown_keys_are_rejected(key):
    with pytest.raises(studio.VoiceSettingsError, match=key):
        studio.validate({key: 1})


@pytest.mark.parametrize("key,bad", [
    ("speed", 0.1), ("speed", 9), ("volume", -1), ("volume", 3),
    ("speed", "fast"), ("speed", True), ("speed", float("nan")),
])
def test_numbers_out_of_range_or_wrong_type(key, bad):
    with pytest.raises(studio.VoiceSettingsError):
        studio.validate({key: bad})


def test_voice_must_be_one_of_the_two():
    assert studio.validate({"kokoro_voice": "bf_emma"}) == {"kokoro_voice": "bf_emma"}
    for bad in ("am_michael", "am_fenrir", "af_sky", "", "../x", None):
        with pytest.raises(studio.VoiceSettingsError):
            studio.validate({"kokoro_voice": bad})


def test_ints_accepted_for_float_fields_and_normalised():
    assert studio.validate({"speed": 1}) == {"speed": 1.0}


def test_describe_and_samples():
    rows = {r["key"]: r for r in studio.describe()}
    assert rows["speed"]["min"] < rows["speed"]["default"] < rows["speed"]["max"]
    assert len(studio.SAMPLE_TEXT) > 100 and studio.SAMPLE_TEXT.count(".") >= 3
    assert len(studio.PRESETS) == 3


def test_old_configs_load_and_map_to_kokoro():
    """Removed keys are ignored; a voice that no longer exists falls back to the default."""
    cfg = VoiceConfig(**{"engine": "piper", "tts_voice": "en_US-amy-medium", "voices_dir": "/x",
                         "length_scale": 1.2, "noise_scale": 0.3, "pitch": 2, "gap_sentence": 0.5,
                         "kokoro_voice": "bf_alice", "kokoro_voice_b": "am_adam", "kokoro_mix": 0.4,
                         "kokoro_model": "int8", "speed": 1.2, "volume": 0.8})
    assert cfg.kokoro_voice == "af_heart" and cfg.speed == 1.2 and cfg.volume == 0.8
    assert not hasattr(cfg, "engine") and not hasattr(cfg, "tts_voice")


def test_out_of_range_saved_numbers_are_clamped_not_fatal():
    cfg = VoiceConfig(speed=40, volume=-3)
    assert 0.5 <= cfg.speed <= 2 and 0 < cfg.volume <= 1.5
