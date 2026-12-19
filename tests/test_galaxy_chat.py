import pytest

from tests.conftest import requires_db
from io_assistant.db import models as m
from io_assistant.galaxy import chat as C
from io_assistant.galaxy.themes import ThemeStore, default_theme, hex_to_hls, NAMED_COLORS

PLANETS = [
    {"id": "family", "label": "Family", "synonyms": ["family", "my family", "relatives"]},
    {"id": "friends", "label": "Friends", "synonyms": ["friends", "friend"]},
    {"id": "work", "label": "Work", "synonyms": ["work", "job", "colleagues"]},
    {"id": "places", "label": "Places", "synonyms": ["places", "place"]},
    {"id": "collection:movie_to_watch", "label": "Movies to watch", "synonyms": ["movies"]},
    {"id": "domain:health", "label": "Health", "synonyms": ["health"]},
]


@pytest.mark.parametrize("text", [
    "make the family planet warmer",
    "give places a desert look",
    "make the family planet blue",
    "Can you turn the work planet into ice?",
    "add rings to the friends planet",
    "reset the family planet",
    "make the health planet glow more",
    "change the colour of the movies planet to gold",
    "please give my family a lava theme",
])
def test_precheck_fires_on_restyle_requests(text):
    assert C.theme_precheck(text, PLANETS)


@pytest.mark.parametrize("text", [
    "what's on the family planet?",
    "which planet has the most people",
    "I went to Lahore with my family",
    "remember that my family likes blue",
    "make a note: work is crazy, needs a fresh look",
    "my sister's favourite colour is red",
    "the movie had a desert planet in it",
    "",
])
def test_precheck_ignores_everything_else(text):
    assert not C.theme_precheck(text, PLANETS)


@pytest.mark.parametrize("text,want", [
    ("make the family planet warmer", "family"),
    ("give places a desert look", "places"),
    ("make the movies planet gold", "collection:movie_to_watch"),
    ("make my relatives planet red", "family"),
    ("the Movies to Watch planet should be icy", "collection:movie_to_watch"),
    ("make the galaxy blue", None),
])
def test_match_planet(text, want):
    p = C.match_planet(text, PLANETS)
    assert (p and p["id"]) == want


def _hue_dist(a, b):
    d = abs(a - b) % 1
    return min(d, 1 - d)


def test_keyword_colour_sets_a_derived_palette():
    cur = default_theme("family")
    p = C.keyword_patch("make the family planet blue", cur)
    assert p["palette"]["primary"] == NAMED_COLORS["blue"]
    assert set(p["palette"]) == {"primary", "secondary", "accent"}
    assert "color" in p["atmosphere"]


def test_keyword_warmer_and_cooler_shift_hue():
    cur = default_theme("friends")       # teal
    warm = C.keyword_patch("make friends warmer", cur)
    cool = C.keyword_patch("make friends cooler", cur)
    h0 = hex_to_hls(cur["palette"]["primary"])[0]
    hw = hex_to_hls(warm["palette"]["primary"])[0]
    hc = hex_to_hls(cool["palette"]["primary"])[0]
    assert _hue_dist(hw, 0.07) < _hue_dist(h0, 0.07)
    assert _hue_dist(hc, 0.62) < _hue_dist(h0, 0.62)


def test_keyword_preset_brings_its_palette_unless_a_colour_is_named():
    cur = default_theme("places")
    p = C.keyword_patch("give places a desert look", cur)
    assert p["surface"] == "desert" and "palette" in p
    p2 = C.keyword_patch("give places an icy look in pink", cur)
    assert p2["surface"] == "ice" and p2["palette"]["primary"] == NAMED_COLORS["pink"]


@pytest.mark.parametrize("text,key,want", [
    ("add rings to the friends planet", ("rings", "enabled"), True),
    ("remove the rings from work", ("rings", "enabled"), False),
    ("family planet with no rings", ("rings", "enabled"), False),
])
def test_keyword_rings(text, key, want):
    p = C.keyword_patch(text, default_theme("work"))
    assert p[key[0]][key[1]] is want


def test_keyword_glow():
    cur = default_theme("work")
    assert C.keyword_patch("make work glow more", cur)["glow"] > cur["glow"]
    assert C.keyword_patch("make work dimmer", cur)["glow"] < cur["glow"]
    assert C.keyword_patch("work planet with no glow", cur)["glow"] == 0.0


def test_keyword_nothing_recognised():
    assert C.keyword_patch("make the family planet sparkle like a dream", default_theme("family")) == {}


def test_wants_reset():
    assert C.wants_reset("reset the family planet")
    assert C.wants_reset("put the work planet back to default")
    assert not C.wants_reset("make the family planet blue")


# --- orchestrator flow (FakeBackend for the model; real DB) -----------------

@pytest.fixture
def orch(config, fake_backend, db, tmp_path):
    from io_assistant.orchestrator import Orchestrator
    config.ui.galaxy_themes = str(tmp_path / "galaxy.json")
    return Orchestrator(config, session_factory=lambda: db, backend=fake_backend)


def _store(tmp_path):
    return ThemeStore(tmp_path / "galaxy.json")


@requires_db
def test_chat_blue_changes_the_family_planet(orch, fake_backend, tmp_path):
    fake_backend.set_theme({})
    r = orch.handle("make the family planet blue")
    t = _store(tmp_path).resolved("family")
    assert t["palette"]["primary"] == NAMED_COLORS["blue"]
    assert "Family" in r.message
    card = r.cards[0]
    assert card.type == "galaxy_theme" and card.planet == "family"
    assert card.theme == t
    # the parser understood it: no model call at all (rules/llm-boundaries.md)
    assert fake_backend.calls == []


@requires_db
def test_chat_model_proposal_is_clamped_and_applied(orch, fake_backend, tmp_path):
    fake_backend.set_theme({"surface": "gas", "glow": 9, "rings": {"enabled": True, "tilt": 500},
                            "palette": {"primary": "#ff5500"}, "sql": "drop table"})
    orch.handle("give the family planet a sunset vibe, make the family planet look like dusk")
    t = _store(tmp_path).resolved("family")
    assert t["surface"] == "gas" and t["glow"] == 1.0
    assert t["rings"] == {**t["rings"], "enabled": True, "tilt": 60.0}
    assert t["palette"]["primary"] == "#ff5500"
    req, planet, current, presets = fake_backend.last_theme_args
    assert planet == "Family" and "desert" in presets and current == default_theme("family")


@requires_db
def test_chat_parser_handles_it_so_the_model_is_never_asked(orch, fake_backend, tmp_path):
    fake_backend.set_theme({"palette": {"primary": "#00ff00"}, "surface": "lava"})
    for text in ("make the family planet blue", "make the friends planet warmer",
                 "give places a desert look", "add rings to the work planet",
                 "make the family planet glow more"):
        orch.handle(text)
    assert "propose_theme" not in fake_backend.calls
    t = _store(tmp_path).resolved("family")
    assert t["palette"]["primary"] == NAMED_COLORS["blue"]
    # a colour request doesn't change the kind of world; the model may only
    # swap the surface when the user asks about the look
    assert t["surface"] == default_theme("family")["surface"]


@requires_db
def test_chat_model_may_change_surface_when_asked_for_a_look(orch, fake_backend, tmp_path):
    fake_backend.set_theme({"surface": "lava", "palette": {"primary": "#ff3300"}})
    orch.handle("give the family planet a sunset style")
    assert _store(tmp_path).resolved("family")["surface"] == "lava"


@requires_db
def test_chat_model_failure_changes_nothing(orch, fake_backend, tmp_path):
    from io_assistant.backend.interface import BackendParseError
    fake_backend.set_theme(BackendParseError("junk"))
    r = orch.handle("make the family planet look like a sunset")
    assert "propose_theme" in fake_backend.calls
    assert _store(tmp_path).resolved("family") == default_theme("family")
    assert r.cards == []


@requires_db
def test_chat_nothing_usable_changes_nothing(orch, fake_backend, tmp_path):
    fake_backend.set_theme({"surface": "plasma"})
    r = orch.handle("make the family planet sparkle like a dream")
    assert _store(tmp_path).resolved("family") == default_theme("family")
    assert r.cards == [] and "colour" in r.message


@requires_db
def test_chat_unknown_planet_asks_which(orch, fake_backend, tmp_path):
    r = orch.handle("make the galaxy blue")
    assert "Which planet" in r.message and "Family" in r.message
    assert "propose_theme" not in fake_backend.calls


@requires_db
def test_chat_reset(orch, fake_backend, tmp_path):
    orch.handle("make the family planet blue")
    orch.handle("reset the family planet")
    assert _store(tmp_path).resolved("family") == default_theme("family")


@requires_db
def test_chat_reaches_learned_planets(orch, fake_backend, db, tmp_path):
    db.add(m.Collection(name="Movies to watch", kind_slug="movie_to_watch",
                        synonyms=["movies"], field_hint={}))
    db.flush()
    orch.handle("make the movies planet gold")
    t = _store(tmp_path).resolved("collection:movie_to_watch")
    assert t["palette"]["primary"] == NAMED_COLORS["gold"]


@requires_db
def test_theme_planet_capability_in_combined_mode(orch, fake_backend, tmp_path):
    from io_assistant.actions.registry import REGISTRY, validate_action
    from io_assistant.models_domain import Step
    assert "theme_planet" in REGISTRY
    assert validate_action("theme_planet", {"planet": "family", "request": "blue", "x": 1}) == (
        "theme_planet", {"planet": "family", "request": "blue"})
    from io_assistant.resolve.dates import local_now
    res = orch._run_action(orch._session_factory(), Step(kind="action", action="theme_planet",
                           args={"planet": "family", "request": "make it red"}),
                           text="family should be red", source="text",
                           captured_at=local_now(), now=local_now(), history=None)
    assert _store(tmp_path).resolved("family")["palette"]["primary"] == NAMED_COLORS["red"]
    assert res.cards[0].planet == "family"


@pytest.mark.parametrize("text,check", [
    ("make the work planet darker", lambda h0, h1: h1[1] < h0[1] - 0.05),
    ("make the work planet lighter", lambda h0, h1: h1[1] > h0[1] + 0.05),
    ("make the work planet more vivid", lambda h0, h1: h1[2] > h0[2] + 0.05),
    ("make the work planet muted", lambda h0, h1: h1[2] < h0[2] - 0.05),
    ("make the work planet pastel", lambda h0, h1: h1[1] > h0[1] and h1[2] < h0[2]),
])
def test_keyword_tone_adjectives(text, check):
    cur = default_theme("work")
    p = C.keyword_patch(text, cur)
    assert check(hex_to_hls(cur["palette"]["primary"]), hex_to_hls(p["palette"]["primary"]))


def test_describe_is_a_template():
    old = default_theme("family")
    new = {**old, "surface": "ice", "rings": {**old["rings"], "enabled": True}}
    assert C.describe("give family an icy look with rings", old, new) == "icy and ringed"
