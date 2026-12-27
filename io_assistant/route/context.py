"""Situation-linked ("next time") reminders. No model (rules/llm-boundaries.md).

"remind me to get toothpaste on my next grocery run", "next time I see Dan ask
about the loan", "before I leave for the airport check the passport": the task
has no date. It is attached to the *context* the sentence names (a list, a
person or a place) and shown when that context comes up later.

- ``parse_trigger(text)``  trigger grammar -> ``Trigger`` (span, label, type, key)
- ``shape_trigger(...)``   makes the extracted record a waiting task on a context
- ``waiting_for(...)``     open undated rows for a context (SQL, no model)
- ``context_answer(...)``  "I'm going for groceries, anything to pick up?" -> reply
- ``back_from(text)``      "back from the pharmacy" -> the context to offer to close
- ``plate_block(...)``     "When you're at X: ..." groups for "what's on my plate"

Storage reuses what exists: a task (or a collection item) with
``attributes = {"trigger": <phrase>, "context": {"key", "label", "type", "at"}}``,
no ``due_at``, plus a ``record_people`` link for a person. No schema change.
Synonyms live in ``_PLACES`` below; add a row to teach IO a new place word.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select

from io_assistant.db import models as m

__all__ = ["Trigger", "parse_trigger", "has_trigger", "shape_trigger", "waiting_for",
           "context_answer", "back_from", "plate_block", "waiting_clause", "is_plate_query"]

# canonical key -> (label, type, "at" phrase, aliases). Longest alias wins.
_PLACES: dict[str, tuple[str, str, str, tuple[str, ...]]] = {
    "groceries": ("Groceries", "list", "shopping for groceries",
                  ("groceries", "grocery", "grocery store", "grocery shop", "grocery shopping",
                   "grocery list", "supermarket", "food shop", "food shopping", "weekly shop",
                   "big shop", "shopping", "shopping list", "the shops", "shops", "shop", "store",
                   "market", "grocer", "grocers", "shopping run", "shop run", "grocery run", "grocery trip",
                   # chains (small seed table; the user teaches others: "Costco is where I get groceries")
                   "kroger", "walmart", "costco", "trader joe's", "trader joes", "tesco", "aldi", "lidl",
                   "safeway", "sainsbury's", "sainsburys", "asda", "morrisons", "waitrose", "whole foods",
                   "publix", "wegmans", "meijer", "carrefour", "coles", "woolworths", "co-op", "iga")),
    "pharmacy": ("Pharmacy", "place", "at the pharmacy",
                 ("pharmacy", "chemist", "chemists", "drugstore", "drug store", "pharmacist", "cvs", "walgreens",
                  "boots", "rite aid", "superdrug", "duane reade", "shoppers drug mart")),
    "hardware store": ("Hardware store", "place", "at the hardware store",
                       ("hardware store", "hardware shop", "hardware", "diy store", "diy shop", "diy", "home depot",
                        "lowe's", "lowes", "b&q", "homebase", "screwfix", "ace hardware", "menards", "bunnings")),
    "post office": ("Post office", "place", "at the post office", ("post office", "post-office")),
    "bank": ("Bank", "place", "at the bank", ("bank",)),
    "library": ("Library", "place", "at the library", ("library",)),
    "airport": ("Airport", "place", "at the airport", ("airport", "terminal", "departures")),
    "office": ("Office", "place", "at the office", ("office", "work", "the office")),
    "home": ("Home", "place", "at home", ("home", "house")),
    "gym": ("Gym", "place", "at the gym", ("gym",)),
    "vet": ("Vet", "place", "at the vet", ("vet", "vets", "veterinarian")),
    "doctor": ("Doctor", "place", "at the doctor's", ("doctor", "doctors", "gp", "surgery", "clinic")),
    "dentist": ("Dentist", "place", "at the dentist", ("dentist", "dentists")),
    "bakery": ("Bakery", "place", "at the bakery", ("bakery", "baker", "bakers")),
    "garden centre": ("Garden centre", "place", "at the garden centre",
                      ("garden centre", "garden center", "nursery")),
}
_ALIAS = {a: k for k, (_l, _t, _a, als) in _PLACES.items() for a in als}
_ALIAS_RE = "|".join(sorted((re.escape(a) for a in _ALIAS), key=len, reverse=True))

_DET = r"(?:(?:the|a|an|my|our|that|this)\s+)?"
_NOUN = r"(?P<n>[\w'&.-]+(?:\s+[\w'&.-]+){0,3}?)"
_END = (r"(?=\s*(?:[,.;:!?]|$)|\s+(?:and|so|then|remind|please|because|i\s+(?:need|have|should|must|"
        r"gotta|want|ought)|to\s+[a-z]+|we\s+(?:need|have|should)|ask|tell|get|buy|grab|bring|check|take|call)\b)")
_SUFFIX = r"(?:\s+(?:run|trip|visit|errand|errands|outing|stop|shop|shopping|round))?"
_PLACE_V = (r"(?:go(?:ing)?|went|do|doing|head(?:ing)?|get(?:ting)?|come|coming|pop(?:ping)?|stop(?:ping)?|"
            r"swing(?:ing)?|drop(?:ping)?|nip(?:ping)?|visit(?:ing)?|be|am|are|'m|'re|im|will\s+be|"
            r"walk(?:ing)?|drive|driving|pass|passing|call(?:ing)?\s+in|pop\s+in)")
_PREP = r"(?:(?:out\s+|back\s+)?(?:to|for|into|by|in|at|down\s+to|over\s+to|round\s+to|past|on)\s+)?"
_PERSON_V = (r"(?:see(?:ing)?|talk(?:ing)?\s+(?:to|with)|speak(?:ing)?\s+(?:to|with)|call(?:ing)?|ring(?:ing)?|"
             r"phone|phoning|text(?:ing)?|messag(?:e|ing)|meet(?:ing)?|bump(?:ing)?\s+into|run(?:ning)?\s+into|"
             r"catch(?:ing)?\s+up\s+with|hear(?:ing)?\s+from|chat(?:ting)?\s+(?:to|with)|email(?:ing)?|"
             r"visit(?:ing)?|(?:am|are|'m|'re)\s+(?:with|seeing|meeting)|be\s+with|am\s+with)")
_NAME = r"(?P<p>[A-Z][\w'-]+(?:\s+[A-Z][\w'-]+)?)"

_PATTERNS: list[tuple[str, re.Pattern]] = [
    # "on my next grocery run", "next pharmacy trip"
    ("place", re.compile(rf"\b(?:(?:on|for|during|at|in)\s+)?(?:my|our|the)?\s*next\s+{_NOUN}\s+(?:run|trip|visit|errand|outing|stop|shop)\b", re.I)),
    # "next trip to the pharmacy"
    ("place", re.compile(rf"\b(?:(?:on|for|during)\s+(?:my|our|the)\s+)?next\s+(?:run|trip|visit|errand|outing|stop)\s+(?:to|at|for|into)\s+{_DET}{_NOUN}{_END}", re.I)),
    # "next time I see Dan" (case-sensitive name; the verb part is case-insensitive)
    ("person", re.compile(rf"\b(?i:(?:the\s+)?next\s+time)\s+(?:(?i:i|we))\s+(?i:{_PERSON_V})\s+(?:(?i:with\s+))?{_NAME}")),
    ("person", re.compile(rf"\b(?i:when|whenever|once|if|as\s+soon\s+as)\s+(?i:i|we)\s+(?i:{_PERSON_V})\s+{_NAME}")),
    # "next time I go to the pharmacy / go grocery shopping / do the shopping"
    ("place", re.compile(rf"\b(?:the\s+)?next\s+time\s+(?:i|we)(?:\s+(?:am|are|'m|'re))?\s+{_PLACE_V}\s+{_PREP}{_DET}{_NOUN}{_SUFFIX}{_END}", re.I)),
    ("place", re.compile(rf"\b(?:the\s+)?next\s+time\s+(?:i|we)(?:'|\s*)?(?:m|re)\s+{_PREP}{_DET}{_NOUN}{_SUFFIX}{_END}", re.I)),
    # "when I'm at / get to / arrive at the office"
    ("place", re.compile(rf"\b(?:when|whenever|once|as\s+soon\s+as|while)\s+(?:i|we)(?:'m|'re|\s*im|\s+am|\s+are|\s+get|\s+got|\s+arrive|\s+reach|\s+go|\s+come|\s+walk\s+in|\s+pass|\s+drive\s+past)\s+{_PREP}{_DET}{_NOUN}{_SUFFIX}{_END}", re.I)),
    # "before I leave for the airport / head to the shops"
    ("place", re.compile(rf"\bbefore\s+(?:i|we)\s+(?:leave|head|go|set\s+off|go\s+out)\s*(?:for|to|towards|from)?\s*{_DET}{_NOUN}{_SUFFIX}{_END}", re.I)),
    ("place", re.compile(rf"\bon\s+(?:my|our)\s+way\s+(?:to|home\s+from|back\s+from)\s+{_DET}{_NOUN}{_SUFFIX}{_END}", re.I)),
]
_NOT_PLACE = re.compile(r"^(?:it|there|here|out|back|that|this|then|now|him|her|them|bed|sleep|"
                        r"the\s+point|a\s+point|time|work\s+on.*|\d.*)$", re.I)
_ACTION = re.compile(r"\b(?:need\s+to|have\s+to|got\s+to|gotta|should|must|remember|don'?t\s+forget|buy|get|"
                     r"pick\s+up|grab|ask|tell|bring|take|call|check|return|drop\s+off|mention|give|show|pay|"
                     r"remind)\b", re.I)


@dataclass
class Trigger:
    span: str          # the words that name the trigger ("on my next grocery run")
    label: str         # "Groceries" / "Dan" / "Pharmacy"
    type: str          # list | place | person
    key: str           # "list:groceries" / "person:dan" / "place:pharmacy"
    at: str            # "shopping for groceries" / "with Dan" / "at the pharmacy"

    def context(self) -> dict:
        return {"key": self.key, "label": self.label, "type": self.type, "at": self.at}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"^(?:the|a|an|my|our)\s+", "", s.strip().lower())).strip(" .,'")


def _place_key(noun: str) -> str | None:
    n = _norm(noun)
    if not n or _NOT_PLACE.match(n):
        return None
    if n in _ALIAS:
        return _ALIAS[n]
    from rapidfuzz import fuzz, process      # a typo ("grocry", "pharmcy")
    best = process.extractOne(n, list(_ALIAS), scorer=fuzz.ratio, score_cutoff=84) if len(n) > 4 else None
    if best:
        return _ALIAS[best[0]]
    m_ = re.search(rf"\b({_ALIAS_RE})\b", n)
    if m_ and len(n.split()) <= 3:       # "weekly grocery shopping", "the big grocery store"
        return _ALIAS[m_.group(1)]
    return None


def parse_trigger(text: str) -> Trigger | None:
    t = re.sub(r"\s+", " ", text or "").strip()
    for kind, pat in _PATTERNS:
        mt = pat.search(t)
        if not mt:
            continue
        span = mt.group(0).strip(" ,.;:!?")
        if kind == "person":
            name = mt.group("p").strip()
            return Trigger(span, name, "person", f"person:{name.lower()}", f"with {name}")
        noun = mt.group("n")
        key = _place_key(noun)
        if key:
            label, typ, at, _ = _PLACES[key]
            return Trigger(span, label, typ, f"{typ}:{key}", at)
        n = _norm(noun)
        if not n or _NOT_PLACE.match(n) or len(n.split()) > 3 or n.split()[0] in _STOP:
            continue
        return Trigger(span, n.capitalize(), "place", f"place:{n}", f"at the {n}")
    return None


_STOP = {"i", "we", "you", "he", "she", "they", "is", "was", "do", "go", "get", "see", "be", "have", "need"}


def has_trigger(text: str) -> bool:
    """A statement-shaped sentence with a trigger and something to do."""
    t = text or ""
    return "?" not in t and parse_trigger(t) is not None and bool(_ACTION.search(t))


# ---------------------------------------------------------------- storing
def _strip_span(text: str, span: str) -> str:
    t = re.sub(re.escape(span), " ", text, count=1, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" ,.;:!?")


_LEAD = re.compile(
    r"^\s*(?:(?:hey\s+|ok(?:ay)?\s+)?io[,:\s]+)?(?:(?:ok(?:ay)?|so|and|also)[\s,]+)*"
    r"(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?|(?:please|pls|plz)\s+|i(?:'d|\s+would)\s+like\s+you\s+to\s+)?(?:please\s+)?"
    r"(?:remind\s+me(?:\s+to)?|don'?t\s+let\s+me\s+forget(?:\s+to)?|do\s+not\s+let\s+me\s+forget(?:\s+to)?|"
    r"remember\s+to|don'?t\s+forget(?:\s+to)?|(?:alert|ping|nudge|notify|prompt)\s+me(?:\s+to)?|"
    r"(?:set|add|make)\s+(?:me\s+)?a\s+reminder(?:\s+to)?)?\s*", re.I)
_SHOP_VERB = re.compile(r"^(?:to\s+)?(?:get|buy|pick\s+up|grab|order)\s+(?:some\s+|a\s+|an\s+|the\s+)?", re.I)
_NEED = re.compile(r"^(?:i\s+)?(?:need\s+to|have\s+to|got\s+to|gotta|should|must)\s+", re.I)


def _task_text(text: str, span: str) -> str:
    """The thing to do: the sentence minus the reminder verb and the trigger words."""
    t = _strip_span(text, span)
    t = _LEAD.sub("", t, count=1)
    t = re.sub(r"^(?:(?:then|,)\s*)+", "", t)
    t = _NEED.sub("", t)
    t = re.sub(r"^(?:to\s+)", "", t).strip(" ,.;:!?")
    t = re.sub(r"\s+(?:and\s+)?(?:remind\s+me|please)$", "", t, flags=re.I).strip(" ,.;:!?")
    t = re.sub(r"\s+(?:and|then|also)$", "", t, flags=re.I).strip(" ,.;:!?")
    return t


def _person_row(session, name: str):
    for e in _known(session, name):
        if e.kind == "person":
            return e
    return None


def _known(session, text):
    from io_assistant.query.memory_route import find_known_entities
    return find_known_entities(session, text)


def _plain_task(r) -> bool:
    return (r.kind in ("task", "groceries") and not (r.due_phrase or r.when_phrase or r.recurrence_phrase
                                                       or r.people or r.places or r.collection))


def _primary(records, what: str):
    """The record that is the thing to do: best word overlap with ``what``, else the first."""
    want = set(what.lower().split())
    return max(records, key=lambda r: len(want & set(r.title.lower().split())), default=None)


def shape_trigger(session, extraction, text: str):
    """Make the store of ``text`` a waiting task on its trigger's context.
    Mutates and returns ``extraction``; returns it unchanged when ``text`` has no
    trigger. The model's record is kept (dates it read out of the trigger words
    are dropped); a record is built here when the model gave none."""
    from io_assistant.collections.registry import resolve_collection
    from io_assistant.models_domain import ExtractedCollection, ExtractedRecord, ExtractionResult
    from io_assistant.resolve.typos import fix_typos

    text = fix_typos(text)
    trig = parse_trigger(text)
    if trig is None:
        return extraction
    if extraction is None:
        extraction = ExtractionResult()
    what = _task_text(text, trig.span)
    rec = _primary(extraction.records, what)
    if rec is not None:     # the model splits one sentence in two ("get toothpaste" / "pick up groceries")
        extraction.records[:] = [r for r in extraction.records if r is rec or not _plain_task(r)]
    if rec is None:
        if not what:
            return extraction
        rec = ExtractedRecord(kind="task", title=what, status="open", confidence=0.9)
        extraction.records.append(rec)
    else:
        if what and (not rec.title.strip() or trig.span.lower() in rec.title.lower()
                     or re.search(r"\bnext\b|\bwhen\b|\bbefore\b", rec.title, re.I)):
            rec.title = what
        rec.title = _strip_span(rec.title, trig.span) or rec.title
    # a waiting task has no date: whatever the model read or invented ("next grocery run", "today") goes
    rec.due_phrase = rec.when_phrase = rec.recurrence_phrase = None
    ctx = trig.context()
    rec.attributes = {**(rec.attributes or {}), "trigger": trig.span, "context": ctx}
    if rec.status is None or rec.collection is None:
        rec.status = "open"
    if trig.type == "list":
        coll = next((c for c in (resolve_collection(session, p) for p in
                                 ("grocery list", "groceries", "shopping list")) if c), None)
        if rec.collection is None:
            item = _SHOP_VERB.sub("", rec.title).strip() or rec.title
            if coll is not None:
                ctx["list"] = coll.name
                rec.kind, rec.title = coll.kind_slug, item
                rec.collection = ExtractedCollection(
                    name=coll.name, checkable=bool((coll.field_hint or {}).get("checkable")))
            else:       # the list does not exist yet: make it, in the same write
                rec.kind, rec.title = "groceries", item
                rec.collection = ExtractedCollection(
                    name="Groceries", item_noun="item", checkable=True,
                    synonyms=["grocery list", "shopping list", "groceries", "shopping"])
            rec.status = "open"
            rec.body = rec.body or trig.span
        ctx["list_kind"] = rec.kind
    else:
        rec.kind = rec.kind if rec.collection else "task"
    if trig.type == "person" and trig.label.lower() not in {p.lower() for p in rec.people}:
        hit = _person_row(session, trig.label)
        rec.people = [*rec.people, hit.name if hit else trig.label]
        if hit:
            ctx["label"] = hit.name.split()[0] if trig.label.lower() == hit.name.split()[0].lower() else hit.name
    return extraction


_YOU = [(r"\bI'm\b|\bim\b", "you're"), (r"\bI've\b", "you've"), (r"\bI'll\b", "you'll"), (r"\bI'd\b", "you'd"),
        (r"\bI\b", "you"), (r"\b(?:my|our)\b", "your"), (r"\bme\b", "you"), (r"\bmyself\b", "yourself")]
OPENERS = ["Okay", "Got it", "Sure"]


def _second_person(span: str) -> str:
    for pat, rep in _YOU:
        span = re.sub(pat, rep, span, flags=re.I)
    return span


def waiting_body(rec) -> str | None:
    """A stored waiting task as a clause ("I'll remind you to … next time you're at …"):
    no model, never a date; None when it isn't a waiting task."""
    attrs = rec.attributes or {}
    ctx = attrs.get("context")
    if not ctx or rec.due_at is not None:
        return None
    title = rec.title.strip().rstrip(".")
    if ctx.get("type") == "list" and not _ACTION.match(title):
        title = f"get {title}"        # the list item "toothpaste" reads "get toothpaste"
    when = _second_person(attrs.get("trigger") or ctx.get("at") or "").strip(" ,.")
    return f"I'll remind you to {title} {when}" if when else None


def waiting_clause(rec) -> str | None:
    body = waiting_body(rec)
    return None if body is None else f"{OPENERS[(rec.id or 0) % len(OPENERS)]}, {body}."


# -------------------------------------------------------------- retrieving
def _open_rows(session):
    return session.execute(
        select(m.Record).where(m.Record.status == "open", m.Record.attributes.has_key("context"))
        .order_by(m.Record.id)).scalars().all()


def _mentions(text: str, name: str, fuzzy: bool = False) -> bool:
    if re.search(rf"(?<![\w]){re.escape(name.lower())}(?:'s)?(?![\w])", text.lower()):
        return True
    if fuzzy and len(name) >= 6 and " " not in name:      # a typo: "Walgrens", "Costko"
        from rapidfuzz import fuzz
        return any(len(w) >= 5 and fuzz.ratio(w, name.lower()) >= 86 for w in re.findall(r"[\w']+", text.lower()))
    return False


def taught_aliases(session) -> dict[str, set[str]]:
    """{context key: {alias}} the user taught ("Costco is where I get groceries")."""
    out: dict[str, set[str]] = {}
    for r in session.execute(select(m.Record).where(
            m.Record.kind == "context_alias", m.Record.status.is_(None))).scalars():
        a = r.attributes or {}
        out.setdefault(a.get("context_key", ""), set()).add(a.get("alias", ""))
    return out


def _entity_keys(session, text: str) -> set[str]:
    """Context keys of known places the text names, by the place's own type or
    aliases ("Kroger", type "supermarket" -> list:groceries)."""
    keys = set()
    for e in _known(session, text):
        if e.kind != "place":
            continue
        row = session.get(m.Place, e.id)
        for w in (row.type, *(row.aliases or [])):
            if w and (k := _place_key(w)):
                keys.add(f"{_PLACES[k][1]}:{k}")
    return keys


def _names_for(session, ctx: dict, taught=None) -> set[str]:
    key = ctx["key"].split(":", 1)[1]
    names = {ctx["label"].lower()}
    if key in _PLACES:
        names |= set(_PLACES[key][3]) | {key}
    names |= (taught if taught is not None else taught_aliases(session)).get(ctx["key"], set())
    if ctx["type"] == "person":
        p = _person_row(session, ctx["label"])
        if p:
            names |= {p.name.lower(), *(a.lower() for a in p.aliases)}
    return {n for n in names if len(n) > 1}


def waiting_for(session, text: str) -> list[tuple[dict, list]]:
    """[(context, [records])] for every context ``text`` mentions that has open
    waiting rows. A list context also reports the list's other open items."""
    rows = _open_rows(session)
    if not rows:
        return []
    taught, ent = taught_aliases(session), _entity_keys(session, text)
    seen: dict[str, tuple[dict, list]] = {}
    for r in rows:
        ctx = r.attributes["context"]
        if ctx["key"] in seen:
            seen[ctx["key"]][1].append(r)
        elif ctx["key"] in ent or any(_mentions(text, n, fuzzy=True)
                                      for n in _names_for(session, ctx, taught)):
            seen[ctx["key"]] = (ctx, [r])
    for key, (ctx, rs) in seen.items():
        kind = ctx.get("list_kind")
        if ctx["type"] == "list" and kind:
            have = {r.id for r in rs}
            more = session.execute(select(m.Record).where(
                m.Record.kind == kind, m.Record.status == "open").order_by(m.Record.id)).scalars().all()
            rs.extend(r for r in more if r.id not in have)
    return list(seen.values())


_ASK = re.compile(r"\b(?:anything|something|what|whats|need|needs|pick\s*up|bring\s+up|mention|forget|"
                  r"remind|waiting|should\s+i|to\s+get|to\s+buy|to\s+ask|to\s+grab)\b", re.I)
_GOING = re.compile(r"\b(?:i'?m|i\s+am|we'?re|we\s+are|im|going|heading|headed|off\s+to|on\s+my\s+way|about\s+to|"
                    r"popping|nipping|leaving|seeing|visiting|meeting|talking\s+to|calling|gonna|i'?ll\s+be|"
                    r"just\s+got\s+to|arrived|dropping\s+by|stopping\s+by|at\s+the)\b", re.I)
_PAST = re.compile(r"\b(?:did|was|were|bought|went|yesterday|last|ago|spent|paid|cost|had|got|saw|met|"
                   r"remind(?:ed)?\s+me\s+(?:to|about)|when\s+did)\b", re.I)
_CMD = re.compile(r"\b(?:remind\s+me\s+to|add|put|note|write\s+down|remember\s+to|don'?t\s+forget)\b", re.I)


def _is_ask(text: str) -> bool:
    t = text or ""
    if _PAST.search(t) and not re.search(r"\b(?:what|anything)\b.*\b(?:need|pick\s*up|get|bring)\b", t, re.I):
        return False
    if _CMD.search(t) or parse_trigger(t) is not None:
        return False
    return bool(_ASK.search(t)) and (("?" in t) or bool(_GOING.search(t))
                                      or bool(re.match(r"^\W*(?:what|anything|is\s+there|do\s+i|at\s+\w+)\b", t, re.I)))


def _bullets(rows) -> str:
    return "\n".join(f"• {r.title.strip()}" for r in rows)


def context_answer(session, text: str, now):
    """A question about / on the way to a context with waiting rows -> (reply,
    ids) from SQL + a template; None when this isn't that. Never a model call."""
    if not _is_ask(text):
        return None
    hits = waiting_for(session, text)
    if not hits:
        return None
    parts, ids = [], []
    for ctx, rows in hits:
        ids += [r.id for r in rows]
        head = {"person": f"For {ctx['label']}:", "list": f"For {ctx['label'].lower()}:"}.get(
            ctx["type"], f"At the {ctx['label'].lower()}:")
        parts.append(f"{head}\n{_bullets(rows)}")
    where = " and ".join(ctx["label"].lower() if ctx["type"] != "person" else ctx["label"]
                         for ctx, _ in hits)
    return ("\n\n".join(parts) + f"\n\nWhen you're back, say “back from {where}” and I'll ask "
            "whether to tick them off."), ids


_BACK = re.compile(
    r"^\W*(?:ok(?:ay)?[,\s]+|right[,\s]+|so[,\s]+)?(?:i'?m\s+|im\s+|i\s+am\s+|we'?re\s+)?"
    r"(?:(?:back|home|returned)\s+(?:from|at)|(?:just\s+)?(?:got\s+(?:everything|all|it\s+all)|bought\s+everything|"
    r"picked\s+up\s+everything|done|finished|did)\s+(?:from\s+|at\s+|with\s+|on\s+)?)\s*(?:the\s+|my\s+)?(?P<n>[\w' -]+?)"
    r"(?:\s+(?:run|trip|shop|shopping|list|errands?))?\s*[.!]*$", re.I)


def back_from(session, text: str):
    """"back from groceries" -> (context, rows) to offer to tick off, or None."""
    mt = _BACK.match(text or "")
    if not mt:
        return None
    hits = waiting_for(session, mt.group("n"))
    return hits[0] if len(hits) == 1 else None


# ------------------------------------------------------------------ plate
_PLATE = re.compile(r"\b(?:on\s+my\s+plate|my\s+to-?do'?s?(?:\s+list)?|what\s+(?:do\s+i\s+have|have\s+i\s+got)\s+"
                    r"(?:on|to\s+do)|what'?s?\s+(?:still\s+)?(?:open|outstanding|pending|waiting|left)|"
                    r"open\s+tasks|summary\s+of\s+my\s+day|today'?s?\s+summary|my\s+day)\b", re.I)


def is_plate_query(text: str) -> bool:
    return bool(_PLATE.search(text or "")) and not re.search(r"\b(?:add|put|remind)\b", text, re.I)


def plate_block(session) -> str:
    groups: dict[str, tuple[dict, list]] = {}
    for r in _open_rows(session):
        c = r.attributes["context"]
        groups.setdefault(c["key"], (c, []))[1].append(r)
    if not groups:
        return ""
    out = []
    for c, rows in groups.values():
        out.append(f"When you're {c.get('at') or 'there'}:\n{_bullets(rows)}")
    return "\n\n".join(out)


# ----------------------------------------------------------------- aliases
_CTX_WORD = r"(?P<c>[\w' -]{3,30}?)"
_TEACH = [re.compile(p, re.I) for p in (
    r"^\W*(?P<a>[\w'&. -]{2,30}?)\s+is\s+(?:where|the\s+place\s+where)\s+i\s+(?:get|buy|do|go\s+for|pick\s+up)\s+(?:my\s+)?" + _CTX_WORD + r"\W*$",
    r"^\W*i\s+(?:usually\s+|always\s+)?(?:shop|do\s+my\s+(?:grocery\s+)?shopping)\s+(?:at|in)\s+(?P<a>[\w'&. -]{2,30}?)\W*$",
    r"^\W*i\s+(?:usually\s+|always\s+)?(?:get|buy)\s+(?:my\s+)?" + _CTX_WORD + r"\s+(?:at|from|in)\s+(?P<a>[\w'&. -]{2,30}?)\W*$",
    r"^\W*(?P<a>[\w'&. -]{2,30}?)\s+(?:=|counts\s+as|means)\s+(?:the\s+)?" + _CTX_WORD + r"\W*$",
)]


_PLAIN = {"lunch", "dinner", "breakfast", "night", "time", "work", "home", "the weekend", "weekends", "sunday",
          "saturday", "monday", "friday", "morning", "evening", "night", "online", "it", "there", "here"}


def is_teaching(session, text: str) -> bool:
    return _parse_teach(session, text) is not None


def teach_alias(session, text: str, now):
    """"Costco is where I get groceries" / "I shop at Costco" / "Costco = groceries":
    remember Costco as an alias of that context. Returns the reply, or None."""
    got = _parse_teach(session, text)
    return _remember_alias(session, got[0], got[1], _PLACES[got[1].split(":", 1)[1]][0], now) if got else None


def _parse_teach(session, text: str):
    for pat in _TEACH:
        mt = pat.match(text or "")
        if not mt:
            continue
        a = re.sub(r"^(?:the|my)\s+", "", mt.group("a").strip(), flags=re.I)
        noun = mt.groupdict().get("c") or "groceries"
        key = _place_key(noun)
        # a proper name ("Costco"); all-lowercase voice text is allowed unless it is a plain word
        if not key or len(a.split()) > 3 or not (a[:1].isupper() or (text == text.lower() and a.lower() not in _PLAIN)) or any(e.kind == "person" for e in _known(session, a)):
            continue
        return a, f"{_PLACES[key][1]}:{key}"
    return None


def _remember_alias(session, alias: str, key: str, label: str, now) -> str:
    low = alias.lower()
    if low in taught_aliases(session).get(key, set()):
        return f"Yes, I already count {alias} as {label.lower()}."
    place = next((e for e in _known(session, alias) if e.kind == "place"), None)
    row = session.get(m.Place, place.id) if place else None
    if row is None:
        row = m.Place(name=alias, type=key.split(":", 1)[1])      # the place entity carries the link too
        session.add(row)
        session.flush()
    utt = session.scalar(select(m.Utterance).order_by(m.Utterance.id.desc()).limit(1))
    if utt is None:
        utt = m.Utterance(text=f"{alias} counts as {label.lower()}", source="text", captured_at=now)
        session.add(utt)
        session.flush()
    rec = m.Record(kind="context_alias", source_utterance_id=utt.id, title=f"{alias} counts as {label.lower()}", status=None,
                   attributes={"alias": low, "context_key": key}, occurred_at=now)
    session.add(rec)
    session.flush()
    session.add(m.RecordPlace(record_id=rec.id, place_id=row.id, role="context_alias"))
    session.flush()
    return f"Got it: {alias} counts as {label.lower()}, so I'll show what's waiting for {label.lower()} when you're there."


_AT_NAME = re.compile(r"\b(?:at|to|in|into|outside|by|from)\s+(?P<x>[A-Z][\w'&.-]*(?:\s+[A-Z][\w'&.-]*){0,2})")
_NOT_NAMES = {"I", "I'm", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
              "January", "February", "March", "April", "May", "June", "July", "August", "September",
              "October", "November", "December", "Christmas", "Today", "Tomorrow", "Home", "Work"}


def guess_question(session, text: str):
    """"I'm at Meijer, what do I need?" with a name nothing knows: one concrete
    question, never a guess. Returns (question, alias, key, ids) or None."""
    if not _is_ask(text) or waiting_for(session, text):
        return None
    mt = _AT_NAME.search(text or "")
    if not mt or mt.group("x").split()[0] in _NOT_NAMES:
        return None
    x = mt.group("x").strip()
    if any(e.kind == "person" for e in _known(session, x)):
        return None
    rows = [r for r in _open_rows(session) if r.attributes["context"]["type"] in ("list", "place")]
    if not rows:
        return None
    ctx = next((r.attributes["context"] for r in rows if r.attributes["context"]["type"] == "list"),
               rows[0].attributes["context"])
    mine = [r for r in rows if r.attributes["context"]["key"] == ctx["key"]]
    what = ctx["label"].lower() if ctx["type"] == "list" else f"the {ctx['label'].lower()}"
    items = ", ".join(r.title for r in mine[:2])
    return (f"Is {x} where you get {what}? I have {items} waiting for that. Reply yes or no.",
            x, ctx["key"], ctx["label"], [r.id for r in mine])
