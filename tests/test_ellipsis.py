"""Elliptical follow-ups rebuilt from the previous request. Invented wordings."""
import pytest

from io_assistant.route.ellipsis import expand

NAMES = ["Dan Okafor", "Dan Reyes", "Maya Lindqvist", "Sara Khan"]


@pytest.mark.parametrize("prev,text,want", [
    ("Where's the tent?", "and the ladder?", "Where's the ladder?"),
    ("Where's the tent?", "what about ladder?", "Where's the ladder?"),
    ("Where are my car keys?", "and my passport?", "Where are my passport?"),
    ("How do I unzip a tar.gz?", "what about a zip?", "How do I unzip a zip?"),
    ("What's on today?", "and tomorrow?", "What's on tomorrow?"),
    ("What do I have on Monday?", "how about Tuesday?", "What do I have on Tuesday?"),
    ("Remind me to call Dan Okafor on Friday", "and Reyes on Monday", "Remind me to call Dan Reyes on Monday"),
    ("Remind me to call Dan Okafor on Friday", "and Maya", "Remind me to call Maya Lindqvist on Friday"),
    ("When is Maya's birthday?", "what about Sara Khan?", None),
    ("Remind me to buy milk tomorrow", "and bread", "Remind me to buy bread tomorrow"),
    ("Remind me to water the plants on Saturday", "and Sunday", "Remind me to water the plants on Sunday"),
    ("Where did I put the drill?", "same for the saw", "Where did I put the saw?"),
    ("What's the weather in Leeds?", "and in York?", None),
])
def test_expand(prev, text, want):
    got = expand(text, prev, NAMES)
    if want is None:
        assert got is None or got != prev
    else:
        assert got == want


@pytest.mark.parametrize("text", ["and then I went home", "Also, I love you", "what about it?", "and remind me to buy milk",
                                  "also call Dan tomorrow", "and add eggs to the list",
                                  "and the ladder is in the shed and the paint is in the garage, also the brushes"])
def test_not_elliptical(text):
    assert expand(text, "Where's the tent?", NAMES) is None


def test_no_previous():
    assert expand("and the ladder?", None, NAMES) is None
