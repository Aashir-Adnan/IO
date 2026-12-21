"""Handoff routing is regex, never a model call."""
import pytest

from io_assistant.coding.intent import parse_followup, parse_handoff


@pytest.mark.parametrize("text, work, project", [
    ("I want the login bug fixed done on webshop", "the login bug fixed", "webshop"),
    ("I want dark mode added done in my blog", "dark mode added", "blog"),
    ("I want tests for the parser done on io-tools.", "tests for the parser", "io-tools"),
    ("have claude code add a README to scratch-repo", "add a README", "scratch-repo"),
    ("ask Claude to fix the failing test in calc", "fix the failing test", "calc"),
    ("get claude code to rename foo to bar on my webshop project",
     "rename foo to bar", "webshop"),
    ("fix the off-by-one in pager in my webshop repo", "fix the off-by-one in pager", "webshop"),
    ("add a CLI flag --verbose in the Blog codebase", "add a CLI flag --verbose", "Blog"),
    ("On webshop, make the header sticky", "make the header sticky", "webshop"),
    ("in my blog repo: bump the version", "bump the version", "blog"),
])
def test_handoff_shapes(text, work, project):
    h = parse_handoff(text)
    assert h is not None, text
    assert h.work == work
    assert h.project == project


@pytest.mark.parametrize("text", [
    "remind me to buy milk in Lahore",
    "I want pizza tonight",
    "what's the weather in Paris",
    "I had lunch with Sara in the city",
    "note that the meeting is on Monday",
    "fix the sink on Saturday",
    "I want that done",
    "",
])
def test_not_a_handoff(text):
    assert parse_handoff(text) is None


@pytest.mark.parametrize("text, action", [
    ("merge it", "merge"), ("Merge the branch", "merge"), ("merge that please", "merge"),
    ("merge the changes", "merge"),
    ("cancel it", "cancel"), ("stop the coding job", "cancel"),
    ("cancel claude code", "cancel"), ("stop the handoff", "cancel"),
    ("how's the coding going?", "status"), ("coding status", "status"),
    ("is claude code done?", "status"),
])
def test_followups(text, action):
    assert parse_followup(text) == action


@pytest.mark.parametrize("text", ["cancel my dentist appointment", "merge the two lists",
                                  "stop", "it"])
def test_not_followups(text):
    assert parse_followup(text) is None


def test_strength():
    # an explicit Claude / repo / project word is a sure handoff; a bare
    # "done on X" / "On X," only counts if X turns out to be a repo
    assert parse_handoff("have claude fix the bug in calc").strong
    assert parse_handoff("fix the bug in my calc repo").strong
    assert not parse_handoff("I want the dishes done on Monday").strong
    assert not parse_handoff("On Monday, call mom").strong
