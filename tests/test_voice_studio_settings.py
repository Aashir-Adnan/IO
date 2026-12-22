"""Server-side validation of the voice studio's settings (ranges in Python)."""
import pytest

from io_assistant.speak import studio


def test_defaults_are_valid_and_match_the_config(config):
    d = studio.defaults()
    assert studio.validate(d) == d
    for k, v in d.items():
        assert getattr(config.voice, k) == v


def test_unknown_key_rejected():
    with pytest.raises(studio.VoiceSettingsError, match="nope"):
        studio.validate({"nope": 1})


@pytest.mark.parametrize("key,bad", [
    ("speed", 0.1), ("speed", 9), ("pitch", 7), ("volume", -1), ("volume", 3),
    ("gap_sentence", -0.1), ("gap_sentence", 5), ("gap_clause", 5),
    ("noise_scale", 2), ("noise_w_scale", 3), ("kokoro_mix", 1.5),
    ("speed", "fast"), ("speed", True), ("speed", float("nan")),
])
def test_numbers_out_of_range_or_wrong_type(key, bad):
    with pytest.raises(studio.VoiceSettingsError):
        studio.validate({key: bad})


def test_choices():
    assert studio.validate({"engine": "kokoro"}) == {"engine": "kokoro"}
    for k, v in [("engine", "espeak"), ("kokoro_model", "fp64"),
                 ("kokoro_voice", "zz_nobody"), ("kokoro_voice_b", "zz_nobody")]:
        with pytest.raises(studio.VoiceSettingsError):
            studio.validate({k: v})
    assert studio.validate({"kokoro_voice_b": ""}) == {"kokoro_voice_b": ""}   # blend off


@pytest.mark.parametrize("name", ["../x", "a/b", "", "a b", "x" * 80, "a\\b"])
def test_piper_voice_name_cannot_escape_the_voices_dir(name):
    with pytest.raises(studio.VoiceSettingsError):
        studio.validate({"tts_voice": name})


def test_ints_accepted_for_float_fields_and_normalised():
    assert studio.validate({"speed": 1}) == {"speed": 1.0}


def test_describe_lists_every_field_with_range_and_engines():
    rows = {r["key"]: r for r in studio.describe()}
    assert rows["noise_scale"]["engines"] == ["piper"]
    assert rows["kokoro_mix"]["engines"] == ["kokoro"]
    assert rows["speed"]["min"] < rows["speed"]["default"] < rows["speed"]["max"]
