"""Post-ASR fuzzy repair: invented mangled transcripts for tricky names (no real
user data), and the false-positive policy. Pure Python."""
import pytest

from io_assistant.resolve.phonetic import Known, apply_hits, code, find_hits

NAMES = ["Al Ameer", "Mehnaz", "Muhammad", "Aashir", "Siobhan", "Nguyen", "Xiaoming",
         "Oleksandr", "Priyanka", "Zeynep"]
KNOWN = [Known("person", i, n) for i, n in enumerate(NAMES)]


def run(text, known=KNOWN):
    return [(h.heard, h.canonical, h.action) for h in find_hits(text, known)]


# (transcript, expected canonical, expected action)
REPAIRS = [
    ("meet all ameer at five", "Al Ameer", "replace"),
    ("call alameer", "Al Ameer", "replace"),          # same letters, wrong break
    ("call al amir tomorrow", "Al Ameer", "ask"),
    ("Mainaz is coming", "Mehnaz", "ask"),
    ("call may naz", "Mehnaz", "ask"),
    ("muhamad is here", "Muhammad", "replace"),
    ("Muhammed called", "Muhammad", "replace"),
    ("text ashir about dinner", "Aashir", "replace"),
    ("a sheer called", "Aashir", "ask"),
    ("shaoming is here", "Xiaoming", "ask"),
    ("show ming called", "Xiaoming", "ask"),
    ("aleksandr called", "Oleksandr", "replace"),
    ("pre yanka's birthday", "Priyanka", "replace"),
    ("zeynap called", "Zeynep", "replace"),
    ("zay nep called", "Zeynep", "replace"),
    ("zane ap called", "Zeynep", "ask"),
]


@pytest.mark.parametrize("text,canon,action", REPAIRS)
def test_repairs(text, canon, action):
    got = run(text)
    assert [(c, a) for _, c, a in got] == [(canon, action)]


def test_replace_keeps_the_rest_of_the_sentence():
    assert apply_hits("meet all ameer at five", find_hits("meet all ameer at five", KNOWN)) \
        == "meet Al Ameer at five"
    t = "pre yanka's birthday"
    assert apply_hits(t, find_hits(t, KNOWN)) == "Priyanka's birthday"


@pytest.mark.parametrize("text", [
    "my niece is visiting", "I have a nice meal", "call mum at five", "a neice called",
    "remind me to buy milk", "win the game tonight", "the meeting is on monday",
    "she was alone", "I'll meet you there", "show me the plan", "open the mail",
    "Aashir is here", "call Al Ameer", "text Priyanka's brother", "Muhammad and Zeynep",
])
def test_no_false_positives(text):
    assert run(text) == []


def test_a_known_name_is_never_replaced_by_another():
    known = KNOWN + [Known("person", 99, "Mohammed")]
    assert run("Mohammed called", known) == []          # exactly a known name
    # equally close to two different people: guess neither
    two = [Known("person", 1, "Mohamed"), Known("person", 2, "Mohammad")]
    assert run("Muhammed called", two) == []


def test_common_word_is_asked_never_silently_replaced():
    k = [Known("person", 1, "Neece")]
    assert [a for _, _, a in run("my niece called", k)] in ([], ["ask"])


def test_short_words_are_left_alone():
    assert run("win", [Known("person", 1, "Nguyen")]) == []


def test_stored_alias_replaces_silently():
    k = [Known("person", 1, "Al Ameer", ("a neice",))]
    h = find_hits("lunch with a neice tomorrow", k)
    assert [(x.name, x.action, x.learned) for x in h] == [("Al Ameer", "replace", True)]
    # an alias that is only common words (a nickname like mum) is left as said
    assert find_hits("call mum", [Known("person", 1, "Fatima Khan", ("mum",))]) == []


def test_first_name_of_a_full_name():
    k = [Known("person", 1, "Mehnaz Khan")]
    assert [(h.name, h.action) for h in find_hits("call mainaz now", k)] == [("Mehnaz", "ask")]


def test_codes_merge_spelling_variants():
    assert code("Muhammad") == code("Mohamad") == code("Muhammed")
    assert code("Siobhan") == code("Shivon")
