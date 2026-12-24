"""Large held-out golden set: schema validation + the model-free (det) subset.
The real-model run is `tests/golden/run.py --set large` (see tests/golden/README.md)."""
import importlib.util
import re
from datetime import datetime
from pathlib import Path

import pytest
import yaml

_spec = importlib.util.spec_from_file_location("golden_checks", Path(__file__).parent / "golden" / "checks.py")
checks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checks)

SPEC = checks.load_large()
SMALL = checks.load()
NOW = datetime.fromisoformat(SPEC["now"])
EXPECT_KEYS = {"route", "none", "new", "changed", "due_on", "due_none", "rrule", "kind_any", "reply_must", "reply_must_any",
               "reply_forbid", "cards_any", "cards_none", "asks", "claim", "may_refuse", "gate"}
DET_KEYS = {"smalltalk", "compound", "date", "rrule", "open_precheck", "mail", "drive"}
TABLES = {"records", "people", "places", "items", "occasions", "collections"}
# det checks IO fails today (the held-out set found them; not fixed in the task that added the set).
KNOWN_GAPS = yaml.safe_load((checks.LARGE / "known_gaps.yaml").read_text()) or {}
DET_CASES = [c for c in SPEC["cases"] if "det" in c]


def _expects(c):
    return [t.get("expect", {}) for t in checks.turns_of(c)]


def test_size_and_coverage():
    cs = SPEC["cases"]
    assert len(cs) >= 800
    assert sum(c["cat"] == "dialog" for c in cs) >= 90
    assert {c["tier"] for c in cs} == {"A", "B", "C"}
    assert len({c["cat"] for c in cs}) >= 40


def test_ids_unique_and_fields_present():
    ids = [c["id"] for c in SPEC["cases"]]
    assert len(ids) == len(set(ids))
    for c in SPEC["cases"]:
        assert c["cat"] in SPEC["categories"], c["id"]
        assert c["tier"] in SPEC["tiers"], c["id"]
        assert c["src"].strip(), c["id"]
        assert ("say" in c) != ("turns" in c), c["id"]
        assert set(c) <= {"id", "cat", "src", "shard", "tier", "say", "turns", "seed", "expect", "det", "files"}, c["id"]
        for s in c.get("seed", []):
            assert s in SPEC["seeds"], (c["id"], s)


def test_dialogs_have_2_to_5_turns():
    for c in SPEC["cases"]:
        if c["cat"] == "dialog":
            assert 2 <= len(c["turns"]) <= 5, c["id"]
        elif "turns" in c:
            assert 2 <= len(c["turns"]) <= 5, c["id"]


def test_expect_keys_and_regexes():
    for c in SPEC["cases"]:
        for t in checks.turns_of(c):
            assert t["say"].strip(), c["id"]
        for e in _expects(c):
            assert set(e) <= EXPECT_KEYS, (c["id"], set(e) - EXPECT_KEYS)
            for k in ("new", "changed"):
                assert set(e.get(k, {})) <= TABLES, c["id"]
            for k in ("reply_must", "reply_must_any", "reply_forbid"):
                for pat in e.get(k, []):
                    re.compile(pat)
            if "due_on" in e:
                datetime.fromisoformat(e["due_on"])


def test_det_keys():
    for c in DET_CASES:
        assert set(c["det"]) <= DET_KEYS, c["id"]
        assert "say" in c, c["id"]


def test_seeds_resolve():
    sys_path_run = Path(__file__).parent / "golden" / "run.py"
    src = sys_path_run.read_text()
    assert "def seed_bundle" in src
    for name, s in SPEC["seeds"].items():
        seen, cur = set(), name
        while "extends" in SPEC["seeds"][cur]:
            cur = SPEC["seeds"][cur]["extends"]
            assert cur in SPEC["seeds"] and cur not in seen
            seen.add(cur)


def test_independent_of_the_170():
    old = {t["say"].strip().lower() for c in SMALL["cases"] for t in checks.turns_of(c)}
    dup = [c["id"] for c in SPEC["cases"] for t in checks.turns_of(c) if t["say"].strip().lower() in old and len(t["say"].split()) > 2]  # yes/no/hi are inherent
    assert not dup, dup


def test_big_seed_is_big():
    assert len(SPEC["seeds"]["big"]["records"]) >= 250


@pytest.mark.parametrize("case", DET_CASES, ids=[c["id"] for c in DET_CASES])
def test_deterministic_layer(case):
    from io_assistant.resolve.dates import local_tz
    det = dict(case["det"], _text=case.get("say", ""))
    err = checks.run_det(det, NOW.replace(tzinfo=local_tz()))
    if case["id"] in KNOWN_GAPS:
        # a known gap that passes now must leave large/known_gaps.yaml
        assert err is not None, f"{case['id']} passes now: remove it from large/known_gaps.yaml"
        pytest.xfail(KNOWN_GAPS[case["id"]])
    assert err is None
