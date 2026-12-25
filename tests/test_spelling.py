"""Spell-out parser: table-driven, no DB, no model."""
import pytest

from io_assistant.resolve.spelling import parse_spelling

CASES = [
    # letters, hyphens, spaces
    ("no, it's A-L A-M-E-E-R", "Al Ameer"),
    ("No it's A-L A-M-E-E-R.", "Al Ameer"),
    ("spell it: A L A M E E R", "Alameer"),
    ("A L A M E E R", "Alameer"),
    ("A-L-A-M-E-E-R", "Alameer"),
    ("A L space A M E E R", "Al Ameer"),
    ("it's spelled A, L, space, A, M, E, E, R", "Al Ameer"),
    ("that's Al Ameer, A-L space A-M-E-E-R", "Al Ameer"),
    ("it's spelled Al Ameer", "Al Ameer"),
    ("I meant Al Ameer", "Al Ameer"),
    ("i meant Al Ameer.", "Al Ameer"),
    ("No, it's Al Ameer", "Al Ameer"),
    ("it should be Al Ameer", "Al Ameer"),
    ("the name is Mehnaz", "Mehnaz"),
    ("it's spelled mehnaz", "Mehnaz"),
    ("spelled M-E-H-N-A-Z", "Mehnaz"),
    ("let me spell it. M E H N A Z", "Mehnaz"),
    ("M. E. H. N. A. Z.", "Mehnaz"),
    ("it's m-e-h-n-a-z", "Mehnaz"),
    ("no, S-I-O-B-H-A-N", "Siobhan"),
    # NATO / "as in"
    ("A as in Alpha, L as in Lima", None),   # only 2 letters: not a spelling
    ("A as in Alpha L as in Lima A as in Alpha M as in Mike E as in Echo E as in Echo R as in Romeo",
     "Alameer"),
    ("it's spelled A for alpha, L for lima, A for alpha, M for mike", "Alam"),
    ("spell it alpha lima alpha mike echo echo romeo", "Alameer"),
    ("no it's Z as in zulu E as in echo Y as in yankee N as in november E as in echo P as in papa",
     "Zeynep"),
    # doubled letters
    ("spelled A L A M double E R", "Alameer"),
    ("it's A-L space A-M double-E R", "Al Ameer"),
    ("spell it A double L A H", "Allah"),
    # voice-transcribed letter names
    ("it's spelled ay el ay em ee ee are", "Alameer"),
    ("spell it ay el space ay em double ee are", "Al Ameer"),
    ("no it's zee ee why en ee pee", "Zeynep"),
    ("spelled oh el ee kay ess ay en dee are", "Oleksandr"),
    # casing / punctuation
    ("a l a m e e r.", "Alameer"),
    ("NO, IT'S A-L A-M-E-E-R!", "Al Ameer"),
    ("Sorry, I meant Priyanka", "Priyanka"),
    ("actually it's X-I-A-O-M-I-N-G", "Xiaoming"),
    ("it is spelled N-G-U-Y-E-N", "Nguyen"),
    # NOT corrections
    ("it's Friday", None),
    ("no it's tomorrow", None),
    ("remind me to call mum at 5 a m", None),
    ("buy milk and eggs", None),
    ("I meant to call him yesterday", None),
    ("what's the weather like", None),
    ("it's a nice day", None),
    ("spell check my essay please and send it to the whole team now", None),
    ("a b", None),
    ("yes", None),
]


@pytest.mark.parametrize("text,want", CASES)
def test_parse_spelling(text, want):
    got = parse_spelling(text)
    assert (got.name if got else None) == want


def test_variant_count():
    assert len(CASES) >= 40
