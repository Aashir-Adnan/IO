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
                   "market", "grocer", "grocers", "shopping run", "shop run")),
    "pharmacy": ("Pharmacy", "place", "at the pharmacy",
                 ("pharmacy", "chemist", "chemists", "drugstore", "drug store", "pharmacist")),
    "hardware store": ("Hardware store", "place", "at the hardware store",
                       ("hardware store", "hardware shop", "hardware", "diy store", "diy shop", "diy")),
    "post office": ("Post office", "place", "at the post office", ("post office", "post-office")),
    "bank": ("Bank", "place", "at the bank", ("bank",)),
    "library": ("Library", "place", "at the library", ("library",)),
    "airport": ("Airport", "place", "at the airport", ("airport",)),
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
    return t


def _person_row(session, name: str):
    for e in _known(session, name):
        if e.kind == "person":
            return e
    return None


def _known(session, text):
    from io_assistant.query.memory_route import find_known_entities
    return find_known_entities(session, text)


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
    rec = extraction.records[0] if extraction.records else None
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
    # dates the model read out of the trigger words ("next grocery run") are not dates
    low = trig.span.lower()
    for f in ("due_phrase", "when_phrase"):
        p = (getattr(rec, f) or "").lower()
        if p and (p in low or low in p or "next" in p and "next" in low):
            setattr(rec, f, None)
    rec.recurrence_phrase = None if rec.recurrence_phrase and rec.recurrence_phrase.lower() in low \
        else rec.recurrence_phrase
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


def waiting_clause(rec) -> str | None:
    """The ack sentence for a stored waiting task, or None when it isn't one."""
    ctx = (rec.attributes or {}).get("context")
    if not ctx or rec.due_at is not None:
        return None
    title = rec.title.strip().rstrip(".")
    lst = re.sub(r"\s+", " ", ctx.get("list") or ctx["label"]).strip()
    where = {"list": f"on your {lst}" + ("" if lst.lower().endswith("list") else " list"), "person": f"for {ctx['label']}"}.get(
        ctx["type"], f"for the {ctx['label'].lower()}")
    when = {"list": f"when you ask about {ctx['label'].lower()}",
            "person": f"when you mention seeing {ctx['label']}"}.get(
        ctx["type"], f"when you're heading to the {ctx['label'].lower()}")
    return (f"I'll keep “{title}” {where} with no date and show it {when}. "
            f"To give it a date, say “move {title.split()[-1] if title else 'it'} to Friday”.")


# -------------------------------------------------------------- retrieving
def _open_rows(session):
    return session.execute(
        select(m.Record).where(m.Record.status == "open", m.Record.attributes.has_key("context"))
        .order_by(m.Record.id)).scalars().all()


def _mentions(text: str, name: str) -> bool:
    return bool(re.search(rf"(?<![\w]){re.escape(name.lower())}(?:'s)?(?![\w])", text.lower()))


def _names_for(session, ctx: dict) -> set[str]:
    key = ctx["key"].split(":", 1)[1]
    names = {ctx["label"].lower()}
    if key in _PLACES:
        names |= set(_PLACES[key][3]) | {key}
    if ctx["type"] == "person":
        p = _person_row(session, ctx["label"])
        if p:
            names |= {p.name.lower(), *(a.lower() for a in p.aliases)}
    return {n for n in names if len(n) > 1}


def waiting_for(session, text: str) -> list[tuple[dict, list]]:
    """[(context, [records])] for every context ``text`` mentions that has open
    waiting rows. A list context also reports the list's other open items."""
    rows = _open_rows(session)
    seen: dict[str, tuple[dict, list]] = {}
    for r in rows:
        ctx = r.attributes["context"]
        if ctx["key"] in seen:
            seen[ctx["key"]][1].append(r)
        elif any(_mentions(text, n) for n in _names_for(session, ctx)):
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
                                      or bool(re.match(r"^\W*(?:what|anything|is\s+there|do\s+i)\b", t, re.I)))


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
