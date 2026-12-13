"""Opt-in quality signal: the agent loop on the real local model.

Canned tasks over a small fake home. Asserts the answer carries the facts that
are only reachable by exploring (grep/read), which is what regressed while
the loop was being tuned on qwen3:4b-instruct-2507 (2026-12-12).
"""
from __future__ import annotations

import os

import pytest

from io_assistant.agent.fs import FsTools
from io_assistant.agent.loop import AgentLoop
from io_assistant.files.paths import AccessGate

pytestmark = [
    pytest.mark.ollama,
    pytest.mark.skipif(os.environ.get("IO_OLLAMA_TESTS") != "1", reason="opt-in"),
]

CASES = [
    ("When does my lease renew, and what's the rent?", ["1,450", "2027"]),
    ("Which of my notes mention Ali? Tell me what each one says.", ["Lahore", "$40"]),
    ("What did I spend on electricity across the bills I have?", ["82", "97"]),
    ("Summarise my Hunza trip plan.", ["Attabad", "180,000"]),
]


@pytest.fixture
def home(tmp_path):
    d = tmp_path / "Documents"
    for sub in ("notes", "finance", "trips/hunza"):
        (d / sub).mkdir(parents=True)
    (d / "finance/lease.md").write_text(
        "# Apartment lease\n\nLandlord: R. Malik\nMonthly rent: $1,450, due on the 1st.\n"
        "Term: 12 months from 2026-04-01.\nRenewal: notify the landlord 60 days before "
        "2027-03-31 to renew.\n")
    (d / "finance/bills.csv").write_text(
        "electricity 2026-10 $82\nelectricity 2026-11 $97\ninternet 2026-11 $65\n")
    (d / "notes/2026-11-02.md").write_text(
        "Coffee with Ali at North Kiln. He is moving to Lahore in January.\n")
    (d / "notes/2026-11-20.md").write_text(
        "Groceries, call mom.\nAli owes me $40 for the concert tickets.\n")
    (d / "trips/hunza/itinerary.txt").write_text(
        "Day 1: Islamabad -> Chilas\nDay 2: Karimabd\nDay 3: Attabad Lake\n"
        "Budget: PKR 180,000 for two\n")
    (d / "notes/todo.md").write_text("- renew passport\n- book dentist\n")
    return tmp_path


def test_agent_finds_facts_by_exploring(config, home):
    # A pass RATE, like test_extractor / test_router: a 4B model sometimes
    # answers from a grep line without reading the file (seen on the lease).
    from io_assistant.backend.local import LocalBackend

    THRESHOLD = 0.75
    files = config.files.model_copy(update={"allowlist_roots": [str(home / "Documents")]})
    passed = 0
    for goal, facts in CASES:
        tools = FsTools(AccessGate(files), files, config.agent,
                        registered_keys=lambda: set(), home=home, undo_root=home / ".undo")
        res = AgentLoop(LocalBackend(config), tools, config=config.agent).run(goal)
        missing = [f for f in facts if f not in res.answer]
        if res.status == "done" and not missing:
            passed += 1
        else:
            print(f"CASE FAIL {goal!r}: status={res.status} missing={missing} "
                  f"steps={[s.name for s in res.steps]} answer={res.answer!r}")
    rate = passed / len(CASES)
    print(f"agent pass rate: {passed}/{len(CASES)} = {rate:.0%}")
    assert rate >= THRESHOLD


def _todo(d):
    t = (d / "notes/todo.md").read_text()
    return "batteries" in t.lower() and "passport" in t and "dentist" in t


def _packing(d):
    p = d / "trips/hunza/packing.md"
    return p.exists() and len([ln for ln in p.read_text().splitlines() if ln.strip()]) >= 3


def _renamed(d):
    g = d / "notes/groceries.md"
    return (g.exists() and not (d / "notes/2026-11-20.md").exists()
            and "$40" in g.read_text())


def _moved(d):
    return (d / "finance/2026/bills.csv").exists() and not (d / "finance/bills.csv").exists()


def _typo(d):
    t = (d / "trips/hunza/itinerary.txt").read_text()
    return "Day 2: Karimabad" in t and "Attabad" in t and "180,000" in t


WRITE_CASES = [
    ("Add 'buy batteries' to my todo list.", _todo),
    ("Make a packing list with at least three items for my Hunza trip, saved as "
     "packing.md next to the itinerary.", _packing),
    ("Rename my note from 2026-11-20 to groceries.md.", _renamed),
    ("Move bills.csv into a new folder called 2026 inside finance.", _moved),
    ("There's a typo in my Hunza itinerary: Karimabd should be Karimabad. Fix it.", _typo),
]


def test_agent_makes_the_asked_change(config, home):
    from io_assistant.backend.local import LocalBackend

    THRESHOLD = 0.75
    files = config.files.model_copy(update={"allowlist_roots": [str(home / "Documents")]})
    passed = 0
    for i, (goal, check) in enumerate(WRITE_CASES):
        h = home.parent / f"h{i}"
        import shutil
        shutil.copytree(home, h)
        f = files.model_copy(update={"allowlist_roots": [str(h / "Documents")]})
        tools = FsTools(AccessGate(f), f, config.agent, registered_keys=lambda: set(),
                        home=h, undo_root=h / ".undo")
        loop = AgentLoop(LocalBackend(config), tools, config=config.agent)
        res = loop.run(goal)
        asks = 0
        while res.status == "paused" and asks < 4:
            asks += 1
            res = loop.resume(approve=True)
        ok = res.status == "done" and check(h / "Documents")
        passed += ok
        if not ok:
            print(f"CASE FAIL {goal!r}: status={res.status} "
                  f"steps={[(s.name, s.ok, s.summary[:80]) for s in res.steps]} "
                  f"answer={res.answer!r}")
    rate = passed / len(WRITE_CASES)
    print(f"agent write pass rate: {passed}/{len(WRITE_CASES)} = {rate:.0%}")
    assert rate >= THRESHOLD


def test_a_question_asks_for_no_write_access(config, home):
    from io_assistant.backend.local import LocalBackend

    files = config.files.model_copy(update={"allowlist_roots": [str(home / "Documents")]})
    tools = FsTools(AccessGate(files), files, config.agent, registered_keys=lambda: set(),
                    home=home, undo_root=home / ".undo")
    res = AgentLoop(LocalBackend(config), tools, config=config.agent).run(
        "What's on my todo list?")
    # read quality is the pass-rate test above; this one is only "a question
    # never asks to change files"
    assert res.status == "done" and res.grants == []
