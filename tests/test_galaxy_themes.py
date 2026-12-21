import pytest
from pydantic import ValidationError

from io_assistant.galaxy import themes as T


def test_default_theme_is_valid_and_stable():
    a = T.default_theme("family")
    assert T.Theme(**a).model_dump() == a
    assert T.default_theme("family") == a
    # a learned planet gets a hash-derived but stable look
    c1 = T.default_theme("collection:movies_to_watch")
    assert c1 == T.default_theme("collection:movies_to_watch")
    assert c1 != T.default_theme("collection:books_to_read")
    assert c1["surface"] in T.PRESETS


def test_core_planets_have_distinct_looks():
    looks = {T.default_theme(p)["palette"]["primary"]
             for p in ("family", "friends", "work", "people", "places", "items", "occasions")}
    assert len(looks) == 7


@pytest.mark.parametrize("raw,want", [
    ("blue", "#3b6cff"), ("#ABC", "#aabbcc"), ("#a1B2c3", "#a1b2c3"),
    ("rgb(255, 0, 10)", "#ff000a"), ("Dark Red", "#8b1a1a"),
    ("nope", None), ("#12", None), (12, None),
])
def test_coerce_color(raw, want):
    assert T.coerce_color(raw) == want


def test_clamp_patch_clamps_drops_and_coerces():
    p = T.clamp_patch({
        "surface": "Desert",
        "palette": {"primary": "orange", "secondary": "bogus", "evil": "#000000"},
        "atmosphere": {"density": 7},
        "rings": {"enabled": "yes", "tilt": -400, "width": 0},
        "glow": -3,
        "sql": "drop table people",
    })
    assert p == {
        "surface": "desert",
        "palette": {"primary": "#ff8a2a"},
        "atmosphere": {"density": 1.0},
        "rings": {"enabled": True, "tilt": -60.0, "width": 0.1},
        "glow": 0.0,
    }


def test_clamp_patch_rejects_unknown_preset_and_non_dict():
    assert T.clamp_patch({"surface": "volcano-of-doom"}) == {}
    assert T.clamp_patch("make it blue") == {}
    assert T.clamp_patch(None) == {}


def test_apply_patch_merges_nested():
    base = T.default_theme("family")
    out = T.apply_patch(base, {"palette": {"primary": "#000001"}, "rings": {"enabled": False}})
    assert out["palette"]["primary"] == "#000001"
    assert out["palette"]["secondary"] == base["palette"]["secondary"]
    assert out["rings"]["enabled"] is False
    assert out["rings"]["tilt"] == base["rings"]["tilt"]
    assert base["rings"]["enabled"] == T.default_theme("family")["rings"]["enabled"]  # not mutated


def test_strict_theme_rejects_bad_values():
    good = T.default_theme("places")
    with pytest.raises(ValidationError):
        T.Theme(**{**good, "surface": "plasma"})
    with pytest.raises(ValidationError):
        T.Theme(**{**good, "glow": 3})
    with pytest.raises(ValidationError):
        T.Theme(**{**good, "palette": {**good["palette"], "primary": "red"}})


def test_store_round_trip_and_reset(tmp_path):
    p = tmp_path / "sub" / "galaxy.json"
    store = T.ThemeStore(p)
    assert store.resolved("family") == T.default_theme("family")
    t = T.apply_patch(T.default_theme("family"), {"surface": "ice"})
    store.put("family", t)
    assert T.ThemeStore(p).resolved("family")["surface"] == "ice"
    T.ThemeStore(p).reset("family")
    assert T.ThemeStore(p).resolved("family") == T.default_theme("family")


def test_store_ignores_a_corrupt_file(tmp_path):
    p = tmp_path / "galaxy.json"
    p.write_text("{nope")
    assert T.ThemeStore(p).resolved("work") == T.default_theme("work")


def test_store_rejects_bad_planet_ids(tmp_path):
    store = T.ThemeStore(tmp_path / "g.json")
    with pytest.raises(ValueError):
        store.put("../../etc", T.default_theme("family"))
