"""The pending question: "continue the thread" (deterministic, no model).

When IO asks a clarifying question ("which folder?", "which person?",
"confirm?") the turn returns a ``PendingQuestion``: the original request, the
question, the numbered candidates and an expiry. It is kept on the
conversation (``ConversationContext.pending``), so the next message is first
tried as an *answer* — a number, an ordinal ("the second one"), a name or path
fragment, yes/no. If it matches, the original request continues with the
choice filled in; if it does not look like an answer it is a new request and
the pending state is dropped silently.

One small API for every ask-point:

    ask = PendingQuestion(handler="open_folder", original=text, question=msg,
                          candidates=[Candidate("1", "Work (/home/a/Docs)", {"path": ...})])
    ...                      # return it on HandleResult.ask
    ans = match_answer(ask, next_text)      # Answer | None
    # the orchestrator routes a matched Answer to the handler registered under
    # `ask.handler` (Orchestrator._continuations) and the request carries on.

Pure Python; ``match_answer`` never calls a model (a model reading an answer
is exactly the "decide entity identity" the llm-boundaries rule forbids, and
a non-answer is common, so a fallback call would tax every new request).
"""
from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from typing import Literal

__all__ = ["Candidate", "PendingQuestion", "Answer", "match_answer", "points_at_it",
           "numbered_lines", "TTL_S", "MAX_TURNS"]

TTL_S = 600          # ten minutes
MAX_TURNS = 3        # re-asks ("still not sure") a pending survives


@dataclass
class Candidate:
    id: str
    label: str                       # what the user sees / may name
    value: dict = field(default_factory=dict)   # what the handler needs (path, entity id…)


@dataclass
class PendingQuestion:
    handler: str                     # key in Orchestrator._continuations
    original: str                    # the user's original message
    question: str                    # what IO asked
    candidates: list[Candidate] = field(default_factory=list)
    args: dict = field(default_factory=dict)    # the request, as far as resolved
    yes_no: bool = False             # a confirmation (no candidate list)
    asked_at: float = field(default_factory=time.time)
    ttl_s: int = TTL_S
    turns: int = 0                   # unanswered re-asks so far
    quiet: bool = False              # context only (IO just opened it): no question was asked

    def expired(self, now: float | None = None) -> bool:
        return (now or time.time()) - self.asked_at > self.ttl_s or self.turns > MAX_TURNS

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, d: dict) -> "PendingQuestion":
        d = dict(d)
        d["candidates"] = [Candidate(**c) for c in d.get("candidates", [])]
        return cls(**d)


@dataclass
class Answer:
    kind: Literal["choice", "yes", "no", "ambiguous"]
    index: int | None = None                       # choice: 0-based
    options: list[int] = field(default_factory=list)   # ambiguous: matching indexes


def numbered_lines(candidates: list[Candidate]) -> str:
    return "\n".join(f"{i}. {c.label}" for i, c in enumerate(candidates, 1))


_ORD = {"first": 1, "1st": 1, "top": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3,
        "fourth": 4, "4th": 4, "fifth": 5, "5th": 5, "sixth": 6, "6th": 6,
        "seventh": 7, "7th": 7, "eighth": 8, "8th": 8, "ninth": 9, "9th": 9,
        "tenth": 10, "10th": 10,
        "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
_LAST = re.compile(r"\b(last|bottom|final)\b")
_NUM = re.compile(r"^(?:(?:number|no\.?|num|option|choice|#)\s*)?(\d{1,2})\s*[.)]?(?:\s*(?:please|thanks|pls))?$")
_ORD_RE = re.compile(r"\b(" + "|".join(sorted((k for k in _ORD if k not in
                       ("one", "two", "three", "four", "five", "six")),
                       key=len, reverse=True)) + r")\b")
# "number two", and a bare "two" (what speech-to-text gives for a spoken answer)
_NUMWORD = re.compile(r"^(?:(?:number|option|choice|no\.?)\s+)?(one|two|three|four|five|six)\s*[.)]?$|^(?:number|option|choice|no\.?)\s+(one|two|three|four|five|six)\b")
_THAT = re.compile(r"^(?:that|this|the|it)(?:\s+one)?$|^that one$|^this one$")
_YES = re.compile(r"^(?:y|yes|yeah|yep|yup|sure|ok|okay|do it|go ahead|go for it|"
                  r"please do|confirm(?:ed)?|correct|right|allow|that'?s right|exactly)\b")
_NO = re.compile(r"^(?:n|no|nope|nah|cancel|don'?t|do not|stop|never ?mind|not now|"
                 r"skip|deny)\b")
_LEAD = re.compile(r"^(?:(?:please|ok|okay|um|uh|well|hmm|yeah|so|and)[\s,]+)+")
_STOP = {"the", "one", "in", "on", "under", "inside", "within", "folder", "directory",
         "dir", "file", "open", "show", "use", "pick", "choose", "take", "go", "with",
         "i", "mean", "meant", "it", "is", "that", "this", "called", "named", "my", "a",
         "an", "please", "from", "of", "to", "at", "and", "then", "want", "its", "it's",
         "would", "like", "for", "me", "now", "which", "ones", "thanks", "thank", "you",
         "who", "guy", "person", "bloke", "lady", "works", "lives"}


# "that's the one, pull it up" / "open it" / "bring that up": points at the one
# candidate with nothing else said
_POINT_WORDS = {"that", "thats", "that's", "this", "the", "one", "it", "its", "it's", "is",
                "open", "pull", "bring", "show", "up", "to", "me", "please", "now", "go",
                "ahead", "and", "yes", "yep", "yeah", "sure", "ok", "okay", "there"}
_POINT_CORE = {"one", "it", "that", "this", "open", "pull", "bring", "show"}


def points_at_it(t: str) -> bool:
    ws = re.findall(r"[a-z']+", t)
    return bool(ws) and set(ws) <= _POINT_WORDS and bool(set(ws) & _POINT_CORE)


def _norm(text: str) -> str:
    t = (text or "").strip().lower().replace("’", "'")
    t = re.sub(r"[?!]+$", "", t).strip()
    t = _LEAD.sub("", t)
    return t.strip().rstrip(".").strip()


def _tokens(s: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", s.lower()) if w]


def match_answer(pq: PendingQuestion, text: str) -> Answer | None:
    """Is `text` an answer to `pq`? An Answer, or None (a new request)."""
    t = _norm(text)
    if not t or len(t.split()) > 9:
        return None
    n = len(pq.candidates)
    m = _NUM.match(t)
    if m and n:
        i = int(m.group(1))
        return Answer("choice", i - 1) if 1 <= i <= n else None
    if pq.yes_no or n == 1:
        if _YES.match(t):
            return Answer("choice", 0) if n == 1 and not pq.yes_no else Answer("yes")
    if _NO.match(t) and not re.match(r"^no\.?\s*\d", t):
        return Answer("no")          # any question can be waved off
    if n == 0:
        return None
    m = _NUMWORD.match(t)
    if m:
        i = _ORD[m.group(1) or m.group(2)]
        return Answer("choice", i - 1) if i <= n else None
    if _LAST.search(t) and len(t.split()) <= 4:
        return Answer("choice", n - 1)
    m = _ORD_RE.search(t)
    if m and len(t.split()) <= 5:
        i = _ORD[m.group(1)]
        return Answer("choice", i - 1) if i <= n else None
    if n == 1 and _THAT.match(t):
        return Answer("choice", 0)
    if n == 1 and points_at_it(t):
        return Answer("choice", 0)
    # a name / path fragment: every content word must be found in exactly one
    words = [w for w in _tokens(t) if w not in _STOP and len(w) > 1]
    if not words:
        return None
    hits: list[int] = []
    for i, c in enumerate(pq.candidates):
        hay = _tokens(c.label + " " + " ".join(str(v) for v in c.value.values()
                                               if isinstance(v, str)))
        if all(any(w == h or (len(w) >= 3 and (h.startswith(w) or w in h)) for h in hay)
               for w in words):
            hits.append(i)
    if len(hits) == 1:
        return Answer("choice", hits[0])
    if len(hits) > 1:
        return Answer("ambiguous", options=hits)
    return None
