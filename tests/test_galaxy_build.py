import datetime as dt

import pytest

from tests.conftest import requires_db
from io_assistant.db import models as m
from io_assistant.galaxy.build import build_galaxy, classify_person

NOW = dt.datetime(2026, 12, 13, tzinfo=dt.timezone.utc)


@pytest.mark.parametrize("kw,want", [
    (dict(roles=["mother"]), "family"),
    (dict(notes="my older sister, lives in Lahore"), "family"),
    (dict(aliases=["Ammi"]), "family"),
    (dict(roles=["colleague"]), "work"),
    (dict(notes="my manager at Acme"), "work"),
    (dict(domains=["job", "job", "social"]), "work"),
    (dict(roles=["friend"]), "friends"),
    (dict(notes="best friend from uni"), "friends"),
    (dict(domains=["social"]), "friends"),
    (dict(), "people"),
    (dict(domains=["health"]), "people"),
    # family wins over work and friends
    (dict(roles=["colleague"], notes="also my cousin"), "family"),
    (dict(roles=["friend", "coworker"]), "work"),
])
def test_classify_person(kw, want):
    assert classify_person(**kw) == want


def test_classify_person_needs_whole_words():
    assert classify_person(notes="works on brothers-in-arms remake") == "people"
    assert classify_person(notes="likes sonnets") == "people"


def _utt(db):
    u = m.Utterance(text="x", source="text", captured_at=NOW)
    db.add(u)
    db.flush()
    return u


def _rec(db, u, title, kind="note", domain=None, **kw):
    r = m.Record(kind=kind, domain=domain, title=title, attributes={},
                 source_utterance_id=u.id, **kw)
    db.add(r)
    db.flush()
    return r


def _planet(g, pid):
    return next((p for p in g["planets"] if p["id"] == pid), None)


@requires_db
def test_build_groups_everything_once(db):
    u = _utt(db)
    mom = m.Person(canonical_name="Ammi", aliases=[], notes="my mother")
    sam = m.Person(canonical_name="Sam", aliases=[])
    zoe = m.Person(canonical_name="Zoe", aliases=[], notes="friend from school")
    bob = m.Person(canonical_name="Bob", aliases=[])
    db.add_all([mom, sam, zoe, bob])
    lahore = m.Place(name="Lahore", type="city", aliases=[])
    car = m.Item(name="Civic", category="car", aliases=[])
    eid = m.Occasion(name="Eid", date=dt.date(2026, 3, 20))
    db.add_all([lahore, car, eid])
    db.flush()

    standup = _rec(db, u, "standup with Sam", kind="meeting", domain="job")
    db.add(m.RecordPerson(record_id=standup.id, person_id=sam.id))
    party = _rec(db, u, "Zoe's birthday party", kind="event", domain="social",
                 occurred_at=NOW)
    db.add(m.RecordPerson(record_id=party.id, person_id=zoe.id))
    db.add(m.RecordPlace(record_id=party.id, place_id=lahore.id))
    gym = _rec(db, u, "leg day", kind="gym_session", domain="health")
    db.add(m.Collection(name="Movies to watch", kind_slug="movie_to_watch",
                        synonyms=["movies"], field_hint={"checkable": True}))
    dune = _rec(db, u, "Dune Part Two", kind="movie_to_watch", domain="learning",
                status="open")
    loose = _rec(db, u, "random thought", kind="note", domain=None)
    db.flush()

    g = build_galaxy(db)
    ids = [p["id"] for p in g["planets"]]
    assert ids[:3] == ["family", "friends", "work"]
    for pid in ("people", "occasions", "places", "items",
                "collection:movie_to_watch", "domain:health", "domain:other"):
        assert pid in ids, pid
    # no empty learned planets
    assert "domain:finance" not in ids and "domain:job" not in ids

    def members(pid):
        return {mm["id"] for mm in _planet(g, pid)["members"]}

    assert members("family") == {f"person:{mom.id}"}
    assert members("friends") == {f"person:{zoe.id}"}
    assert members("work") == {f"person:{sam.id}", f"record:{standup.id}"}
    assert members("people") == {f"person:{bob.id}"}
    assert members("occasions") == {f"occasion:{eid.id}", f"record:{party.id}"}
    assert members("places") == {f"place:{lahore.id}"}
    assert members("items") == {f"item:{car.id}"}
    assert members("collection:movie_to_watch") == {f"record:{dune.id}"}
    assert members("domain:health") == {f"record:{gym.id}"}
    assert members("domain:other") == {f"record:{loose.id}"}

    # every member appears on exactly one planet
    all_ids = [mm["id"] for p in g["planets"] for mm in p["members"]]
    assert len(all_ids) == len(set(all_ids))

    coll = _planet(g, "collection:movie_to_watch")
    assert coll["label"] == "Movies to watch" and coll["kind"] == "collection"
    assert coll["synonyms"] == ["movies"]

    edges = {tuple(e) for e in g["edges"]}
    assert (f"record:{party.id}", f"person:{zoe.id}") in edges
    assert (f"record:{party.id}", f"place:{lahore.id}") in edges
    assert (f"record:{standup.id}", f"person:{sam.id}") in edges

    zoe_m = next(mm for mm in _planet(g, "friends")["members"])
    assert zoe_m["etype"] == "person" and zoe_m["eid"] == zoe.id and zoe_m["label"] == "Zoe"
    assert zoe_m["weight"] == 1
    assert _planet(g, "family")["theme"]["surface"]
    assert g["total"] == len(all_ids)
    assert "gas" in g["presets"]


@requires_db
def test_core_planets_exist_even_when_empty(db):
    g = build_galaxy(db)
    ids = [p["id"] for p in g["planets"]]
    assert ids[:3] == ["family", "friends", "work"]
    assert all(p["count"] == 0 for p in g["planets"])


@requires_db
def test_member_cap_keeps_the_true_count_and_most_linked_first(db):
    u = _utt(db)
    places = [m.Place(name=f"P{i}", aliases=[]) for i in range(7)]
    db.add_all(places)
    db.flush()
    r = _rec(db, u, "trip")
    db.add(m.RecordPlace(record_id=r.id, place_id=places[5].id))
    db.flush()
    g = build_galaxy(db, member_cap=3)
    p = _planet(g, "places")
    assert p["count"] == 7 and len(p["members"]) == 3
    assert p["members"][0]["id"] == f"place:{places[5].id}"


@requires_db
def test_theme_overrides_are_applied(db, tmp_path):
    from io_assistant.galaxy.themes import ThemeStore, apply_patch, default_theme
    store = ThemeStore(tmp_path / "g.json")
    store.put("family", apply_patch(default_theme("family"), {"surface": "ice"}))
    g = build_galaxy(db, themes=store)
    assert _planet(g, "family")["theme"]["surface"] == "ice"
    assert _planet(g, "work")["theme"] == default_theme("work")
