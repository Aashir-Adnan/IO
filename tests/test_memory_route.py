"""Deterministic memory routing (query/memory_route.py): questions about the
user's own life or about a known person/place/item go to memory before the
model planner and never to the file agent.

The fixture below is the import session's 14-question test (2026-12-14),
with synthetic names standing in for the real ones, plus
the Maya questions from the recall bug report. Before this router, none of
them was routed without the model, and the planner sent 7 of the 14 to the
file agent ("unknown")."""
import pytest

from tests.conftest import requires_db

from io_assistant.query.memory_route import (
    KnownEntity, classify_memory_question, match_entities,
)

# Names as they are in the user's tables (people / places / items).
KNOWN = [
    KnownEntity("person", 1, "Maya", ()),
    KnownEntity("person", 2, "Nadia Rahman", ()),
    KnownEntity("person", 3, "Tom Alder", ()),
    KnownEntity("place", 4, "Riverton", ()),
    KnownEntity("place", 5, "US", ()),
    KnownEntity("place", 6, "Lahore", ()),
    KnownEntity("item", 7, "IO", ()),
    KnownEntity("item", 8, "Zenbook 14", ("my laptop",)),
    KnownEntity("item", 9, "Skylark", ()),
]

# (question, expected route kind)
MEMORY_FIXTURE = [
    # the import session's 14
    ("Where do I live?", "personal"),
    ("Who is Nadia Rahman?", "about"),
    ("What laptop do I have?", "personal"),
    ("What graphics card is in my PC?", "personal"),
    ("Where did I work before?", "personal"),
    ("When did I leave Acme?", "personal"),
    ("Which companies rejected me?", "personal"),
    ("What projects have I built?", "personal"),
    ("What's my chess rating?", "personal"),
    ("What games do I play?", "personal"),
    ("Who is Tom Alder?", "about"),
    ("What languages do I speak?", "personal"),
    ("Where did I buy my PC parts?", "personal"),
    ("What Linux setup do I run?", "personal"),
    # the recall bug report
    ("Who is Maya?", "about"),
    ("who's maya", "about"),
    ("Tell me about Maya", "about"),
    ("What do you know about Maya?", "about"),
    ("Where does Maya live and work?", "entity"),
    ("Where does Maya work now?", "entity"),
    ("When is Maya's birthday?", "entity"),
    ("Is Maya coming to dinner?", "entity"),
    ("What is Skylark?", "about"),
    ("Did I call the dentist?", "personal"),
    ("Have I paid rent this month?", "personal"),
    ("When is my next dentist appointment?", "personal"),
    ("How much did I spend on groceries?", "personal"),
    ("IO, who is Maya?", "about"),
    # a capitalised name IO has never heard of: still memory, never the agent
    ("Who is Zara Khan?", "unknown_name"),
]

NOT_MEMORY = [
    "hi",
    "I live in Riverton",                       # a statement: store
    "Maya is moving to Berlin next month",      # a statement: store
    "remind me to call Maya tomorrow",          # a command: store
    "How do I install docker on Arch?",         # how-to: agent / web
    "How can I speed up my laptop?",            # advice
    "What should I cook tonight?",              # advice
    "What's in my Downloads folder?",           # files
    "Find my resume pdf",                       # files
    "Where is my tax document?",                # files
    "What's my disk usage?",                    # system
    "How much free space do I have?",           # system
    "How tall is Mount Everest?",               # general knowledge
    "Who is the president of France?",          # general knowledge
    "What's the capital of Peru?",
    "Tell us a joke",                           # "US" is a place, but not this "us"
    "open my documents folder",
    "remind me to call mum, and what are my tasks?",   # compound: the planner splits it
    "add milk to my shopping list?",                    # a command
    "what's in my shopping list?",                      # listing: the planner
    "what's in my notes",
]


@pytest.mark.parametrize("q,kind", MEMORY_FIXTURE)
def test_memory_questions_route_to_memory(q, kind):
    r = classify_memory_question(q, match_entities(q, KNOWN))
    assert r is not None, q
    assert r.kind == kind, (q, r)


@pytest.mark.parametrize("q", NOT_MEMORY)
def test_other_turns_are_left_alone(q):
    assert classify_memory_question(q, match_entities(q, KNOWN)) is None, q


def test_fixture_score():
    """The before/after number reported for the routing fix: all of them."""
    routed = sum(
        classify_memory_question(q, match_entities(q, KNOWN)) is not None
        for q, _ in MEMORY_FIXTURE
    )
    assert routed == len(MEMORY_FIXTURE)


def test_entity_matching_is_word_bounded_and_longest_first():
    assert [e.name for e in match_entities("who is mayan art", KNOWN)] == []
    assert [e.name for e in match_entities("Tell me about Nadia Rahman", KNOWN)] == ["Nadia Rahman"]
    # a short all-caps name only matches in its own case
    assert match_entities("tell us more", KNOWN) == []
    assert [e.name for e in match_entities("Is the US big?", KNOWN)] == ["US"]
    # "IO, ..." addresses the assistant; it is not a question about the item
    assert match_entities("IO, where is Lahore?", KNOWN)[0].name == "Lahore"
    assert all(e.name != "IO" for e in match_entities("IO, where is Lahore?", KNOWN))
    # aliases count
    assert [e.name for e in match_entities("what's wrong with my laptop", KNOWN)] == [
        "Zenbook 14"]


def test_about_carries_the_entity_and_unknown_carries_the_name():
    r = classify_memory_question("Who is Maya?", match_entities("Who is Maya?", KNOWN))
    assert r.entity.name == "Maya"
    r = classify_memory_question("Who is Zara Khan?", [])
    assert r.name == "Zara Khan" and r.entity is None


@requires_db
def test_a_first_name_alone_finds_the_one_person_who_has_it(db):
    from io_assistant.db import models as m
    from io_assistant.query.memory_route import find_known_entities
    db.add_all([m.Person(canonical_name="Dan Okafor", aliases=[]),
                m.Person(canonical_name="Sara Khan", aliases=[]),
                m.Person(canonical_name="Tom Alder", aliases=[]),
                m.Person(canonical_name="Tom Reyes", aliases=[])])
    db.flush()
    for q in ("When is Dan's birthday?", "wen is dans birthdy", "who is Dan?"):
        (e,) = find_known_entities(db, q)
        assert e.name == "Dan Okafor", q
    assert find_known_entities(db, "When is Tom's birthday?") == []   # two Toms: not guessed
    assert find_known_entities(db, "What did Dan Okafor say?")[0].name == "Dan Okafor"
