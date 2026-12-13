"""Opt-in quality signal: the read-only agent loop on the real local model.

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
        "Day 1: Islamabad -> Chilas\nDay 2: Karimabad\nDay 3: Attabad Lake\n"
        "Budget: PKR 180,000 for two\n")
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
                        registered_keys=lambda: set(), home=home)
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
