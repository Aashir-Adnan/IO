"""Deterministic memory routing: is this turn a question about the user's own
life, or about a person / place / item IO already knows? No model.

Deterministic first (rules/llm-boundaries.md). Before this, every such
question went through the model planner, and the local 4B marked half of
them "unknown", so they reached the file agent ("I don't have information").
This check runs before the planner. A hit goes to memory, never to the file
agent.

Routes:

| kind         | shape                                         | answered by                  |
|--------------|-----------------------------------------------|------------------------------|
| about        | who is / tell me about / what is <known name> | query/profile.py (template)  |
| entity       | any other question naming a known entity      | query/profile.py (template)  |
| personal     | wh-question or yes/no about "I" / "my"        | QueryPipeline (plan, phrase) |
| unknown_name | who is <Capitalised Name> IO has never heard  | template ("nothing on X")    |

The entity match is a substring lookup over people / places / items names and
aliases, word-bounded here in Python. Names of three letters or fewer ("US",
"IO") match only in their own case, so "tell us" is not about the US.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import text as sql

from io_assistant.route.reminder import is_reminder_request

__all__ = [
    "KnownEntity", "MemoryRoute", "classify_memory_question",
    "find_known_entities", "match_entities",
]


@dataclass(frozen=True)
class KnownEntity:
    kind: str                 # person | place | item
    id: int
    name: str                 # canonical name
    aliases: tuple[str, ...] = ()
    said: str = ""            # the text that matched in the question


@dataclass(frozen=True)
class MemoryRoute:
    kind: str                         # about | entity | personal | unknown_name
    entity: KnownEntity | None = None
    name: str | None = None           # unknown_name: the name as said


# "IO, …" / "hey IO …" addresses the assistant.
_ADDRESS = re.compile(r"^\s*(?:hey\s+|ok(?:ay)?\s+)?io\b[,:!\s]*", re.I)
_FILLER = re.compile(r"^\s*(?:so|and|ok(?:ay)?|hey|um+|uh+|well)\b[,\s]+", re.I)

_WH = (r"who|whom|whose|what|what'?s|whats|where|where'?s|when|when'?s|which"
       r"|how\s+(?:many|much|often|long|old|tall|far)|why")
_YN = r"is|are|was|were|does|did|has|have|had|do|am"
_QUESTION_START = re.compile(rf"^(?:{_WH}|{_YN})\b", re.I)

# "who is X", "tell me about X", "what is X" (X = the rest of the sentence).
_ABOUT = re.compile(
    r"^(?:who(?:'s|\s+is|\s+was|\s+are)"
    r"|what(?:'s|\s+is|\s+was)"
    r"|(?:can|could)\s+you\s+tell\s+me\s+about"
    r"|tell\s+me\s+(?:more\s+|everything\s+|something\s+)?about"
    r"|what\s+(?:do|did)\s+(?:you|we|i)\s+(?:know|have|remember|say|tell\s+you)\s+(?:about|on)"
    r"|what\s+else\s+do\s+you\s+know\s+about"
    r"|remind\s+me\s+(?:about|who)"
    r"|anything\s+(?:about|on)|info\s+on|what\s+about)"
    r"\s+(?P<rest>.+?)\s*[?.!]*\s*$",
    re.I,
)
_CAP_NAME = re.compile(r"^[A-Z][\w'\-]+(?:\s+[A-Z][\w'\-]+){0,3}$")

_FIRST_PERSON = re.compile(r"\b(?:i|me|my|mine|myself|i'?ve|i'?m|i'?d)\b", re.I)
# Advice and how-to are not memory: "how do I…", "what should I…".
_ADVICE = re.compile(
    r"\b(?:can|could|should|would|will|shall|might|must|may)\s+i\b"
    r"|^how\s+(?:do|does|can|to|should|would)\b|^do\s+i\s+need\b|\bshould\b",
    re.I,
)
# Files, folders and the machine itself belong to the file agent.
_NOT_MEMORY = re.compile(
    r"\b(?:files?|folders?|director(?:y|ies)|pdfs?|docx?|documents?|downloads"
    r"|desktop|photos?|pictures?|images?|screenshots?|videos?|disk|storage"
    r"|free\s+space|cpu|ram|battery|ip\s+address|wi-?fi|processes|uptime"
    r"|kernel|open|show\s+me)\b|\.\w{2,4}\b",
    re.I,
)


# Left to the planner, which splits multi-step turns and knows the folder /
# collection listings: a compound turn ("remind me…, and what are my
# tasks?"), a command with a question tacked on, and "what's in my …".
_COMPOUND = re.compile(r"[,;]\s*(?:and|then|also|plus)\b|\band\s+(?:also|then)\b", re.I)
_COMMAND = re.compile(
    r"^(?:remind|add|create|set|schedule|note|remember|save|put|call|text|email|send"
    r"|book|buy|make|cancel|delete|mark|track|play|find|search|list)\b", re.I)
_WHATS_IN = re.compile(r"^what(?:'?s|\s+is)\s+in\s+(?:my|the)\b", re.I)


def _strip_lead(text: str) -> str:
    t = _ADDRESS.sub("", text or "", count=1)
    return _FILLER.sub("", t, count=1).strip()


def _is_question(t: str) -> bool:
    return bool(_QUESTION_START.match(t) or _ABOUT.match(t) or t.rstrip().endswith("?"))


def _norm(s: str) -> str:
    return re.sub(r"[\s\W_]+", " ", s.lower()).strip()


def _occurs(name: str, text: str) -> bool:
    """Word-bounded, and case-exact for names of three letters or fewer."""
    if not name.strip():
        return False
    flags = 0 if len(name.strip()) <= 3 else re.I
    return re.search(rf"(?<![\w']){re.escape(name.strip())}(?![\w])", text, flags) is not None


def match_entities(text: str, candidates: list[KnownEntity]) -> list[KnownEntity]:
    """The known entities named in ``text``, longest match first; a match
    inside a longer one is dropped ("Maya" inside "Maya Khan")."""
    t = _strip_lead(text)
    hits: list[KnownEntity] = []
    for e in candidates:
        for label in (e.name, *e.aliases):
            if label and _occurs(label, t):
                hits.append(KnownEntity(e.kind, e.id, e.name, e.aliases, said=label))
                break
    hits.sort(key=lambda e: -len(e.said))
    out: list[KnownEntity] = []
    for e in hits:
        if any(e.said.lower() in o.said.lower() for o in out):
            continue
        if any(o.kind == e.kind and o.id == e.id for o in out):
            continue
        out.append(e)
    return out


def find_known_entities(session, text: str) -> list[KnownEntity]:
    """People / places / items whose name or an alias appears in ``text``.
    Postgres narrows by substring; match_entities applies word bounds."""
    t = (text or "").lower()
    if not t.strip():
        return []
    rows = session.execute(sql(
        """
        SELECT 'person' AS kind, id, canonical_name AS name, aliases FROM people
         WHERE strpos(:t, lower(canonical_name)) > 0
            OR EXISTS (SELECT 1 FROM unnest(aliases) a WHERE strpos(:t, lower(a)) > 0)
        UNION ALL
        SELECT 'place', id, name, aliases FROM places
         WHERE strpos(:t, lower(name)) > 0
            OR EXISTS (SELECT 1 FROM unnest(aliases) a WHERE strpos(:t, lower(a)) > 0)
        UNION ALL
        SELECT 'item', id, name, aliases FROM items
         WHERE strpos(:t, lower(name)) > 0
            OR EXISTS (SELECT 1 FROM unnest(aliases) a WHERE strpos(:t, lower(a)) > 0)
        """
    ), {"t": t}).all()
    cands = [KnownEntity(r.kind, r.id, r.name,
                         tuple(a for a in (r.aliases or []) if len(a.strip()) >= 2))
             for r in rows if len((r.name or "").strip()) >= 2]
    have = {(c.kind, c.id) for c in cands}
    cands += _first_name_hits(session, t, have)
    return match_entities(text, cands)


def _first_name_hits(session, t: str, have: set) -> list[KnownEntity]:
    """"When is Dan's birthday?" names Dan Okafor by his first name. Counts
    only when exactly one person has that first name; "dans" (a dropped
    apostrophe) counts too. Two Toms are never guessed."""
    rows = session.execute(sql(
        """
        SELECT id, canonical_name AS name, aliases, lower(split_part(canonical_name, ' ', 1)) AS first,
               count(*) OVER (PARTITION BY lower(split_part(canonical_name, ' ', 1))) AS n
          FROM people
         WHERE position(' ' in trim(canonical_name)) > 0
           AND length(split_part(canonical_name, ' ', 1)) >= 3
        """
    )).all()
    out = []
    for r in rows:
        if r.n != 1 or ("person", r.id) in have:
            continue
        if re.search(rf"(?<![\w'])(?:{re.escape(r.first)})(?:'s|\u2019s|s)?(?![\w])", t):
            first = r.name.split()[0]
            out.append(KnownEntity("person", r.id, r.name,
                                   (*(a for a in (r.aliases or []) if len(a.strip()) >= 2),
                                    first, first + "s")))
    return out


def classify_memory_question(text: str, entities: list[KnownEntity]) -> MemoryRoute | None:
    """None unless ``text`` is a question for memory. ``entities`` are the
    known entities it names (find_known_entities / match_entities)."""
    t = _strip_lead(text)
    if not t or not _is_question(t) or len(t.split()) > 25:
        return None
    if is_reminder_request(t) or _NOT_MEMORY.search(t) or _COMPOUND.search(t) or _COMMAND.match(t) \
            or _WHATS_IN.match(t):
        return None

    about = _ABOUT.match(t)
    if about:
        rest = re.sub(r"^(?:the\s+)?", "", about.group("rest"), flags=re.I).strip()
        rest_n = _norm(re.sub(r"'s$", "", rest))
        for e in entities:
            if rest_n in {_norm(e.said), _norm(e.name)}:
                return MemoryRoute("about", entity=e)
        is_who = t.lower().startswith("who")
        if is_who and _CAP_NAME.match(rest) and not entities:
            return MemoryRoute("unknown_name", name=rest)

    if entities and not _ADVICE.search(t):
        return MemoryRoute("entity", entity=entities[0])

    if _FIRST_PERSON.search(t) and not _ADVICE.search(t):
        return MemoryRoute("personal")
    return None
