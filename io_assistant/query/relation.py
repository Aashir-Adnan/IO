""""What is my fiancé's name?" / "who's my landlord?": one of the user's people
named by their relation to the user, answered from that person's rows.

Deterministic (rules/llm-boundaries.md): a regex reads the relation, a fixed
table of relation words keeps it to people ("what's my wifi password" is not
one), SQL + a word match finds the person whose notes or aliases hold it, or a
fact linked to them that says it ("Sara Malik is my fiancee"). The sources are
only that person's rows that state the relation, never a broad search: the
live bug was "104 memories used" for this question. None when it isn't such a
question or no person fits (the query pipeline then answers as before).
"""
from __future__ import annotations

import re
import unicodedata

from sqlalchemy import or_, select

from io_assistant.db import models as m
from io_assistant.query.intents import IntentAnswer

__all__ = ["relation_answer", "parse_relation"]

_Q = re.compile(
    r"^(?:(?:can|could) you\s+)?(?:remind me|tell me|do you know)?\s*"
    r"(?:(?P<wh>what(?:'s|s| is)?|who(?:'s|s| is)?)\s+)?my\s+(?P<rel>[a-z-]+?)(?:'s|s')?"
    r"(?:\s+(?P<name>name|called))?(?:\s+is)?\s*\??$")

# one relation word -> the spellings that mean it (unaccented, lower case)
_REL = {
    "fiance": {"fiance", "fiancee"}, "fiancee": {"fiance", "fiancee"},
    "wife": {"wife"}, "husband": {"husband"}, "spouse": {"spouse", "wife", "husband"},
    "partner": {"partner"}, "girlfriend": {"girlfriend", "gf"}, "boyfriend": {"boyfriend", "bf"},
    "boss": {"boss", "manager"}, "manager": {"manager", "boss"},
    "landlord": {"landlord", "landlady"}, "landlady": {"landlady", "landlord"},
    "mum": {"mum", "mom", "mother"}, "mom": {"mom", "mum", "mother"},
    "mother": {"mother", "mum", "mom"}, "dad": {"dad", "father"}, "father": {"father", "dad"},
    "sister": {"sister"}, "brother": {"brother"}, "son": {"son"}, "daughter": {"daughter"},
    "aunt": {"aunt"}, "uncle": {"uncle"}, "cousin": {"cousin"}, "niece": {"niece"},
    "nephew": {"nephew"}, "grandma": {"grandma", "grandmother"},
    "grandmother": {"grandmother", "grandma"}, "grandpa": {"grandpa", "grandfather"},
    "grandfather": {"grandfather", "grandpa"}, "dentist": {"dentist"}, "doctor": {"doctor", "gp"},
    "gp": {"gp", "doctor"}, "therapist": {"therapist"}, "accountant": {"accountant"},
    "lawyer": {"lawyer", "solicitor"}, "solicitor": {"solicitor", "lawyer"},
    "neighbour": {"neighbour", "neighbor"}, "neighbor": {"neighbor", "neighbour"},
    "coworker": {"coworker", "colleague"}, "colleague": {"colleague", "coworker"},
    "roommate": {"roommate", "flatmate"}, "flatmate": {"flatmate", "roommate"},
    "trainer": {"trainer"}, "mechanic": {"mechanic"}, "plumber": {"plumber"},
    "babysitter": {"babysitter"}, "nanny": {"nanny"}, "tutor": {"tutor"},
}
_SHOW = {"fiance": "fiancé", "fiancee": "fiancée"}


def _plain(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower().replace("’", "'")


def parse_relation(text: str) -> set[str] | None:
    """The relation's spellings, or None when the text isn't "who/what is my <relation>"."""
    t = _plain(text).strip().rstrip("?.! ")
    mt = _Q.match(t)
    if not mt or not (mt.group("wh") or mt.group("name")):
        return None
    return _REL.get(mt.group("rel"))


def _says(text: str, words: set[str]) -> str | None:
    for w in re.findall(r"[a-z]+", _plain(text)):
        if w in words:
            return w
    return None


def relation_answer(session, text: str) -> IntentAnswer | None:
    words = parse_relation(text)
    if words is None:
        return None
    found: dict[int, tuple[m.Person, str]] = {}
    for p in session.execute(select(m.Person)).scalars():
        w = _says(" ".join([p.notes or "", *(p.aliases or [])]), words)
        if w:
            found[p.id] = (p, w)
    facts = session.execute(
        select(m.Record, m.RecordPerson.person_id)
        .join(m.RecordPerson, m.RecordPerson.record_id == m.Record.id)
        # SQL narrows by stem (accents differ: "fiancée"), Python checks the word
        .where(or_(*[f.ilike(f"%{w[:5]}%") for w in words for f in (m.Record.title, m.Record.body)]))
    ).all()
    sources: dict[int, list[int]] = {}
    for rec, pid in facts:
        w = _says(f"{rec.title} {rec.body or ''}", words)
        if not w:
            continue
        sources.setdefault(pid, []).append(rec.id)
        if pid not in found and (p := session.get(m.Person, pid)) is not None:
            found[pid] = (p, w)
    if not found:
        return None
    people = sorted(found.values(), key=lambda pw: pw[0].canonical_name)
    word = _SHOW.get(people[0][1], people[0][1])
    if len(people) == 1:
        reply = f"Your {word} is {people[0][0].canonical_name}."
    else:
        names = [p.canonical_name for p, _ in people]
        reply = f"You've told me about {len(names)}: " + ", ".join(names[:-1]) + f" and {names[-1]}."
    ids = [i for p, _ in people for i in sources.get(p.id, [])][:3]
    return IntentAnswer(text=reply, record_ids=ids)
