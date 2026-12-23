"""The running summary of a chat: deterministic and extractive.

``fold(summary, messages)`` reads the turns that fell out of the verbatim
window and keeps what matters, by code (regex + the messages' own metadata),
no model:

  Goals    what the user asked for (their requests/questions, newest last)
  Facts    what they told IO (statements about themselves, dates, numbers)
  Names    people / places / things mentioned
  Files    paths and "<x> folder" in play
  Decided  answers to IO's questions ("which folder?" -> "the second one")
  Open     IO questions still unanswered
  IO did   what IO did (first sentence of its answers/acks)

Each list is capped (oldest dropped first), so the whole summary stays small
however long the chat runs. ``render(summary, budget)`` prints it as compact
text within a budget. An optional model-written ``gist`` (summariser.py,
background, idle-only) sits on top of this; it is a polish, never required.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from io_assistant.conversation.budgets import Budget

__all__ = ["ChatSummary", "fold", "render", "summary_text"]

_CAPS = {"goals": 6, "facts": 8, "names": 14, "files": 8, "decided": 6,
         "open": 3, "did": 6}
_LABEL = {"open": "Open", "goals": "Asked", "decided": "Decided", "files": "Files",
          "names": "Names", "facts": "Facts", "did": "IO did"}
# printed in this order; trimmed from the bottom when the budget is tight
_ORDER = ["open", "facts", "decided", "files", "goals", "names", "did"]


@dataclass
class ChatSummary:
    goals: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    decided: list[str] = field(default_factory=list)
    open: list[str] = field(default_factory=list)
    did: list[str] = field(default_factory=list)
    folded: int = 0                      # turns folded in so far

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, d: dict | None) -> "ChatSummary":
        d = d or {}
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def empty(self) -> bool:
        return not any(getattr(self, k) for k in _CAPS)


_PATH = re.compile(r"(?<![\w:/])((?:~|/)[\w.\-]+(?:/[\w.\- ]*[\w.\-])*/?)")
_FOLDER_REF = re.compile(r"\b(?:the\s+|my\s+)?([A-Za-z][\w\-]*(?:\s[A-Za-z][\w\-]*)?)\s+folder\b", re.I)
_CAP_WORD = re.compile(r"\b[A-Z][a-z]{1,}(?:\s[A-Z][a-z]{1,})?\b")
_NAME_CUE = re.compile(r"\b(?:with|to|from|call|meet|met|email|text|ask|tell|about|for|"
                       r"at|in|visit(?:ed)?)\s+([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)")
_STOPCAP = {"I", "The", "My", "What", "When", "Where", "Who", "Why", "How", "Which",
            "Can", "Could", "Would", "Should", "Do", "Does", "Did", "Is", "Are", "Was",
            "Were", "It", "This", "That", "And", "But", "Yes", "No", "Ok", "Okay",
            "Please", "Thanks", "Thank", "Hello", "Hi", "Hey", "Show", "Open", "Tell",
            "Remind", "Add", "Find", "Set", "Make", "Let", "Also", "Then", "Today",
            "Tomorrow", "Yesterday", "Monday", "Tuesday", "Wednesday", "Thursday",
            "Friday", "Saturday", "Sunday", "January", "February", "March", "April",
            "May", "June", "July", "August", "September", "October", "November",
            "December", "IO", "Documents", "Downloads", "Pictures", "Desktop"}
_NOT_A_FOLDER_NAME = {"the", "my", "that", "this", "these", "those", "a", "an", "which", "of",
                      "in", "each", "every", "any", "one", "your", "our", "current", "same", "other"}
_STATEMENT = re.compile(r"^(?:i|my|we|our|he|she|they|[a-z]+'s)\b|\b\d{1,4}\b", re.I)
_QUESTION = re.compile(r"\?\s*$|^(?:what|when|where|who|why|how|which|can|could|do|does|did|is|are|"
                       r"show|list|find|open|tell|give|remind|add|set|make|create|send|"
                       r"search|play|call|check|delete|remove|move|rename)\b", re.I)


def _clip(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _first_sentence(s: str, n: int = 110) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    m = re.match(r"(.+?[.!?])(?:\s|$)", s)
    return _clip(m.group(1) if m else s, n)


def _push(lst: list[str], item: str, cap: int) -> None:
    item = item.strip()
    if not item:
        return
    low = item.lower()
    lst[:] = [x for x in lst if x.lower() != low]
    lst.append(item)
    del lst[:-cap]


def _salience(item: str) -> int:
    """How worth keeping a stated fact is (code, not a model): numbers/dates
    and proper names make a fact specific; chatter makes it forgettable."""
    return (2 * bool(re.search(r"\d", item))
            + 2 * bool(re.search(r"(?<=\s)[A-Z][a-z]+", item))
            + 1 * bool(re.search(r"\b(?:my|our|i'm|i am|i have|i['’]ve)\b", item, re.I)))


def _push_ranked(lst: list[str], item: str, cap: int) -> None:
    """Like _push, but when over the cap the *least salient* item goes first
    (oldest among equals), so an early specific fact outlives later chatter."""
    _push(lst, item, 10**6)
    while len(lst) > cap:
        worst = min(range(len(lst)), key=lambda i: (_salience(lst[i]), i))
        lst.pop(worst)


def _names(text: str) -> list[str]:
    out = [m.group(1) for m in _NAME_CUE.finditer(text) if m.group(1) not in _STOPCAP]
    # a capitalised word that is not the first word of a sentence
    for m in _CAP_WORD.finditer(text):
        w = m.group(0)
        pre = text[: m.start()].rstrip()
        if w.split()[0] in _STOPCAP or not pre or pre[-1] in ".!?\n":
            continue
        out.append(w)
    return out


def fold(summary: ChatSummary, messages: list[dict]) -> ChatSummary:
    """Fold `messages` (oldest first; dicts with role/text/kind/intent) into
    `summary`. Returns the same, updated object."""
    s = summary
    prev_q: str | None = None            # IO's last question, awaiting an answer
    if any(m["role"] == "user" for m in messages):
        s.open.clear()                   # the user spoke on: older questions were dealt with
    for msg in messages:
        text = (msg.get("text") or "").strip()
        if not text:
            continue
        s.folded += 1
        # paths and names come from what the user said, and from IO's replies
        # only when IO showed them a place (a folder it opened): commands and
        # prose in an explanation ("/dev/sdX1") are not "files in play"
        shown = msg["role"] == "user" or msg.get("kind") in ("gallery", "files", "gate")
        if shown:
            for p in _PATH.findall(text):
                _push(s.files, p.rstrip("/.,;:)"), _CAPS["files"])
            for f in _FOLDER_REF.findall(text):
                if f.split()[0].lower() not in _NOT_A_FOLDER_NAME:
                    _push(s.files, f"{f} folder", _CAPS["files"])
        if msg["role"] == "user":
            for n in _names(text):
                _push(s.names, n, _CAPS["names"])
        if msg["role"] == "user":
            words = text.split()
            if prev_q is not None and prev_q in s.open:
                s.open.remove(prev_q)    # the user came back to it: no longer open
            if prev_q is not None and len(words) <= 5 and not text.endswith("?"):
                _push(s.decided, f"{_clip(text, 40)} (to: {_clip(prev_q, 60)})",
                      _CAPS["decided"])
            elif _QUESTION.search(text):
                _push(s.goals, _clip(text, 110), _CAPS["goals"])
            elif _STATEMENT.search(text):
                _push_ranked(s.facts, _clip(text, 110), _CAPS["facts"])
            else:
                _push(s.goals, _clip(text, 110), _CAPS["goals"])
            prev_q = None
        else:
            kind = msg.get("kind")
            if kind == "gate" or text.rstrip().endswith("?"):
                q = _first_sentence(text.split("\n")[0], 90)
                prev_q = q
                _push(s.open, q, _CAPS["open"])
            else:
                prev_q = None
                if kind != "error":
                    _push(s.did, _first_sentence(text), _CAPS["did"])
    return s


def _line(key: str, items: list[str], room: int) -> str:
    """`Label: a; b; c`, dropping the oldest items until it fits `room`."""
    items = list(items)
    while items:
        line = f"{_LABEL[key]}: " + "; ".join(items)
        if len(line) <= room:
            return line
        items.pop(0)
    return ""


def render(summary: ChatSummary, gist: str, budget: Budget) -> str:
    """The summary as compact text within `budget.summary` characters."""
    room = budget.summary
    lines: list[str] = []
    if gist:
        g = _clip(gist, max(40, room * 2 // 5))
        lines.append(g)
        room -= len(g) + 1
    for key in _ORDER:
        items = getattr(summary, key)
        if not items or room < 24:
            continue
        line = _line(key, items, min(room, max(70, budget.summary * 45 // 100)))
        if line:
            lines.append(line)
            room -= len(line) + 1
    return "\n".join(lines)


def summary_text(summary: ChatSummary, gist: str = "") -> str:
    """Untrimmed (up to the caps) — for tests and the UI."""
    return render(summary, gist, Budget(total=10**6, summary=10**6, turns=0))
