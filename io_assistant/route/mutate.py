"""Edit / delete commands against what IO already has (no model call).

Grammar: VERB + TARGET [+ LIST] [+ NEW DATE]
  drop: delete | remove | cancel | drop | scrap | erase | bin | get rid of | clear
        "take|cross|strike X off <list>", "remove X from <list>"
  move: move | push | shift | reschedule | postpone | bump | change | put X back
        "... to|till|until|for|on <date>", "make X (earlier|later)?, <date>",
        "X (task)? should be (on) <date> (not <date>)"
  text: rename | edit | fix the typo | update the text -> an honest "can't yet"
The target is matched against existing records in Python (rapidfuzz on content
words); a clear match acts, several close ones ask which, none says so. Never
stores the command as a note.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["Mutation", "parse_mutation", "target_words", "match_records"]

_LEAD = (r"^\W*(?:(?:hey\s+)?io[,:\s]+)?(?:(?:ok(?:ay)?|so|and|also|please|pls|actually|oh)[\s,]+)*"
         r"(?:(?:can|could|will|would)\s+you\s+(?:please\s+)?)?(?:please\s+)?")
_DROP_V = r"(?:delete|remove|cancel|drop|scrap|erase|bin|trash|get\s+rid\s+of|clear|kill|axe|ditch|lose)"
_MOVE_V = (r"(?:move|push|shift|reschedule|postpone|bump|change|switch|bring\s+forward|pull\s+forward|"
           r"put\s+off|update|set)")
_LISTED = r"(?:my|the|our)\s+(?P<list>[\w' -]{0,30}?)\s*(?:list|groceries|to-?dos?|todo)"
_TAIL = r"\s*(?:[,;.]\s*(?P<why>.*))?$"

_DROP_RE = [
    re.compile(_LEAD + rf"(?:take|cross|strike|knock|tick)\s+(?P<t>.+?)\s+off\s+{_LISTED}{_TAIL}", re.I),
    re.compile(_LEAD + rf"{_DROP_V}\s+(?P<t>.+?)\s+(?:from|off)\s+{_LISTED}{_TAIL}", re.I),
    re.compile(_LEAD + rf"{_DROP_V}\s+(?P<t>(?:the|my|that|this|our)\b.+?){_TAIL}", re.I),
]
_WHEN = r"(?P<d>.+?)"
_MOVE_RE = [
    re.compile(_LEAD + rf"(?:{_MOVE_V}|put)\s+(?P<t>(?:the|my|our|that|this)\b.+?)\s+(?:back\s+)?"
               rf"(?:to|till|until|til|for|on|onto|at|into)\s+{_WHEN}\s*[.!?]*$", re.I),
    re.compile(r"^\W*(?P<t>(?:the|my)\b.+?)\s+(?:should|needs\s+to)\s+be\s+"
               rf"(?:on\s+|at\s+|for\s+)?{_WHEN}(?:,?\s+not\s+.*)?\s*[.!?]*$", re.I),
]
_MAKE_RE = re.compile(_LEAD + r"make\s+(?P<rest>(?:the|my|our)\b.+?)\s*[.!?]*$", re.I)
_BOUNDARY = re.compile(r"[\s,]+(?:due|earlier|later|sooner|to|till|until|for|on|at|by)\b[\s,]*", re.I)


def _split_when(rest: str) -> tuple[str | None, str | None]:
    """"the passport task due on Monday" -> ("the passport task", "on Monday"):
    the leftmost boundary word whose remainder is a date that grounds."""
    from datetime import datetime
    from io_assistant.resolve.dates import ground
    probe = datetime(2026, 1, 5, 9, 0)
    for b in _BOUNDARY.finditer(rest):
        tail = rest[b.end():].strip(" ,")
        tail = re.sub(r"^(?:(?:due|earlier|later|sooner)[\s,]+)+", "", tail, flags=re.I)
        r = ground(tail, probe) if tail else None
        if r is not None and r.ok and r.value is not None:
            return rest[: b.start()].strip(" ,"), tail
    return None, None


_TEXT_RE = re.compile(
    _LEAD + r"(?:rename|retitle|edit|fix\s+(?:the\s+)?(?:typo|spelling|wording)|reword|update\s+the\s+(?:text|wording|title))\b"
    r"\s+(?P<t>.*)$", re.I)

_GENERIC = frozenset(
    "the my our a an that this those these task tasks reminder reminders note notes item items entry entries "
    "event events appointment appointments thing things one ones to-do todo to do list for about with of "
    "please thanks thing stuff record".split())
_RECENT = re.compile(r"\b(?:i\s+just\s+(?:set|made|added|created|saved)|(?:the\s+)?last\s+one|(?:the\s+)?previous\s+one|"
                     r"you\s+just\s+(?:set|made|added|saved))\b", re.I)


@dataclass
class Mutation:
    kind: str                 # "drop" | "move" | "text"
    target: str               # the words that name the record
    when: str | None = None   # new date phrase (move)
    list_name: str | None = None
    recent: bool = False      # "the reminder I just set": the last record of this chat


def target_words(target: str) -> list[str]:
    from io_assistant.resolve.typos import fix_typos
    words = re.findall(r"[\w']+", fix_typos(target or "").lower())
    return [w for w in words if w not in _GENERIC]


def parse_mutation(text: str) -> Mutation | None:
    t = (text or "").strip()
    if not t or len(t.split()) > 20 or t.rstrip().endswith("?"):
        return None
    m = _TEXT_RE.match(t)
    if m:
        return Mutation("text", m.group("t"))
    for rx in _DROP_RE:
        m = rx.match(t)
        if m:
            tgt = m.group("t")
            if not target_words(tgt) and not _RECENT.search(tgt):
                return None          # "delete that": parse_edit owns it
            return Mutation("drop", tgt, list_name=(m.groupdict().get("list") or None),
                            recent=bool(_RECENT.search(tgt)))
    m = _MAKE_RE.match(t)
    if m:
        tgt, when = _split_when(m.group("rest"))
        if tgt and when and target_words(tgt):
            return Mutation("move", tgt, when=when, recent=bool(_RECENT.search(tgt)))
    for rx in _MOVE_RE:
        m = rx.match(t)
        if m:
            tgt, when = m.group("t"), m.group("d")
            if not target_words(tgt) and not _RECENT.search(tgt):
                return None
            return Mutation("move", tgt, when=when.strip(" ,"), recent=bool(_RECENT.search(tgt)))
    return None


def match_records(rows: list, target: str, list_name: str | None = None) -> list:
    """Records the target names, best first: [one] for a clear match, several
    when close, [] for none. Each content word is scored against its best title
    word (typo-tolerant: "plumer" ~ "plumber"); the score is their mean, so every
    word the user said has to be there. A list name breaks ties."""
    from rapidfuzz import fuzz
    words = target_words(target)
    if not words or not rows:
        return []
    lw = set(target_words(list_name or ""))
    scored = []
    for r in rows:
        toks = re.findall(r"[\w']+", (r.title or "").lower())
        if not toks:
            continue
        s = sum(max(fuzz.ratio(w, t) for t in toks) for w in words) / len(words)
        if lw and lw & set(re.findall(r"[a-z']+", f"{r.kind} {r.domain or ''}".lower().replace("_", " "))):
            s += 3
        scored.append((s, r))
    if not scored:
        return []
    scored.sort(key=lambda x: -x[0])
    best = scored[0][0]
    if best < 80:
        return []
    return [r for s, r in scored if s >= best - 4][:4]
