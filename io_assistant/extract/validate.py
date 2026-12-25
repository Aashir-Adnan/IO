"""Deterministic check on an extraction: is each record really a to-do?

Small local models file plain facts as tasks ("Sam plays guitar" -> task "play
guitar", due today) and past events as open or done tasks ("I lent my camera to
Sam"). Whether a record may be an open task is decided here, in Python, from the
user's own words — the model is not consulted (rules/llm-boundaries.md).

A record may stay a task/chore, or keep an open/done status, only when the
utterance carries a to-do cue:

- explicit cue words: remind me, need to, have to, must, should, don't forget,
  remember to, make sure, add a task, todo, asked/told me to, I'll / I'm going to;
- or, when the sentence is not a past-tense statement: an imperative opening
  verb ("Buy milk", "Please call Mum") or a future / recurring time expression
  (tomorrow, tonight, next Tuesday, on Friday, every Monday ...).

Otherwise the record is downgraded: a task becomes an `event` (past tense) or a
`note` (a fact), its status is cleared, and a date phrase is kept only if the
user actually said it (as `when_phrase`; never a due date). List items (a record
with a `collection`, or a kind that is a registered list) are left alone.
"""
from __future__ import annotations

import re

from io_assistant.models_domain import ExtractionResult, normalize_kind

__all__ = ["enforce_task_cues", "has_todo_cue", "is_past_statement"]

_TASK_KINDS = {"task", "chore"}

_EXPLICIT_CUE = re.compile(
    r"\bremind(?:er)?s?\b|\bremind me\b"
    r"|\brecu[eé]rdame\b|\brappelle-moi\b|\byaad dilana\b|\byaad dila\b"
    r"|\b(?:need|needs|have|has|got)\s+to\b|\bgotta\b|\bmust\b|\bshould\b|\bought to\b"
    r"|\bdon'?t\s+(?:let\s+me\s+)?forget\b|\bdo not\s+(?:let\s+me\s+)?forget\b"
    r"|\bremember\s+to\b|\bmake\s+sure\b"
    r"|\b(?:add|note|create|make|set)\b.{0,30}\b(?:task|to-?do|reminder|list)\b"
    r"|\bto-?do\b|^\s*task\s*:"
    r"|\b(?:asked|told|wants|want|needs)\s+me\s+to\b"
    r"|\bi'?ll\b|\bi\s+will\b|\bi'?m\s+(?:going|gonna|planning)\s+to\b"
    r"|\bi\s+am\s+(?:going|planning)\s+to\b|\bi\s+plan\s+to\b",
    re.I,
)

_FUTURE_TIME = re.compile(
    r"\btomorrow\b|\btonight\b|\blater\b|\bsoon\b|\bupcoming\b"
    r"|\bnext\s+(?:week|weekend|month|year|time|morning|evening|"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b"
    r"|\bthis\s+(?:evening|afternoon|weekend|week|month)\b"
    r"|\b(?:on|by|before|until|this)\s+(?:mon|tues|wednes|thurs|fri|satur|sun)day\b"
    r"|\bin\s+(?:a|an|\d+|a few|two|three)\s+(?:minute|hour|day|week|month)s?\b"
    r"|\bby\s+(?:the\s+)?(?:end|\d)"
    r"|\bevery\b|\beach\s+(?:day|week|month|morning|evening|night)\b"
    r"|\b(?:daily|weekly|monthly|fortnightly)\b",
    re.I,
)

# Opening verbs that make a sentence an instruction to self ("Buy milk").
_IMPERATIVE_VERBS = (
    "buy|get|pick|call|phone|ring|text|email|message|reply|send|book|pay|renew|"
    "schedule|submit|finish|clean|fix|wash|water|feed|take|bring|return|check|"
    "cancel|order|write|print|post|mail|sign|file|ask|tell|invite|visit|meet|"
    "collect|drop|grab|charge|update|install|clear|tidy|sort|organise|organize|"
    "prepare|prep|cook|make|plan|research|review|read|watch|study|practice|"
    "practise|go|walk|run|apply|register|confirm|change|replace|repair|wrap|"
    "pack|move|start|follow"
)
_IMPERATIVE = re.compile(
    rf"^\s*(?:please\s+|pls\s+|and\s+|also\s+|then\s+)?(?:{_IMPERATIVE_VERBS})\b",
    re.I,
)

_NOT_PAST_ED = {
    "need", "needed", "feed", "seed", "speed", "bleed", "breed", "proceed",
    "succeed", "exceed", "bed", "shed", "red", "wed",
}
_IRREGULAR_PAST = (
    "lent|went|had|did|saw|met|bought|got|made|took|gave|ran|ate|read|wrote|"
    "spoke|sold|left|paid|spent|found|lost|sent|came|told|began|brought|caught|"
    "drove|flew|fell|felt|forgot|heard|kept|knew|led|lit|meant|rode|rang|sang|"
    "sat|slept|stood|swam|taught|thought|threw|understood|woke|won|wore|"
    "broke|chose|drank|forgave|hid|hung|let|put|quit|said|set|shut|split|"
    "spread|was|were"
)
# subject: a pronoun or a capitalised name (case-sensitive, so "my used car"
# is not a past-tense clause); the verb part is case-insensitive
_PAST_VERB = re.compile(
    r"\b(?:[Ii]|[Ww]e|[Hh]e|[Ss]he|[Tt]hey|[A-Z][a-z]+)\s+"
    rf"(?i:(?:just\s+|already\s+|finally\s+|recently\s+)?"
    rf"(?:(?P<irr>{_IRREGULAR_PAST})|(?P<ed>[a-z]{{2,}}ed)))\b",
)
_PAST_OPENER = re.compile(
    rf"^\s*(?:just\s+)?(?:{_IRREGULAR_PAST}|[a-z]{{3,}}ed)\b", re.I,
)
_PAST_TIME = re.compile(
    r"\byesterday\b|\blast\s+(?:night|week|weekend|month|year|time|"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b|\b\w+\s+ago\b"
    r"|\bearlier\s+today\b",
    re.I,
)

_STOP = {"the", "a", "an", "on", "at", "in", "of", "by", "for", "to", "this", "that"}


def has_todo_cue(text: str) -> bool:
    """True when the user's words ask for something to be done (an explicit
    cue anywhere, or — outside a past-tense statement — an imperative opening
    verb or a future/recurring time expression)."""
    t = text or ""
    if _EXPLICIT_CUE.search(t):
        return True
    if is_past_statement(t):
        return False
    return bool(_IMPERATIVE.search(t) or _FUTURE_TIME.search(t))


def is_past_statement(text: str) -> bool:
    t = text or ""
    if _PAST_TIME.search(t):
        return True
    if _PAST_OPENER.search(t) and not _IMPERATIVE.search(t):
        return True
    for mt in _PAST_VERB.finditer(t):
        if mt.group("irr"):
            # "I read" / "I set" / "I put" are present tense too; count them
            # only for unambiguous forms
            if mt.group("irr").lower() not in {"read", "let", "put", "quit", "set",
                                               "shut", "split", "spread", "hit"}:
                return True
        elif mt.group("ed").lower() not in _NOT_PAST_ED:
            return True
    return False


def _stated(phrase: str | None, text: str) -> bool:
    """Did the user actually say (something of) this date phrase?"""
    if not phrase:
        return False
    words = [w for w in re.findall(r"[a-z0-9]+", phrase.lower()) if w not in _STOP]
    low = text.lower()
    return bool(words) and any(re.search(rf"\b{re.escape(w)}", low) for w in words)


_NOT_A_NAME = re.compile(
    r"^(?:him|her|them|he|she|they|it|me|i|us|you|someone|somebody|anyone|"
    r"(?:the|a|an)\s+.+)$", re.I)


def enforce_task_cues(
    result: ExtractionResult, utterance: str, *, list_kinds: set[str] = frozenset(),
) -> ExtractionResult:
    """Downgrade records that are not to-dos (see module docstring). Mutates
    and returns ``result``. ``list_kinds`` are the registered collection slugs."""
    if result is None:
        return result
    from io_assistant.resolve.typos import fix_typos
    utterance = fix_typos(utterance)
    # a pronoun or a bare "the bank" is not a person: nobody to remember
    result.people = [p for p in result.people if not _NOT_A_NAME.match(p.name.strip())]
    cue = has_todo_cue(utterance)
    past = is_past_statement(utterance)
    for rec in result.records:
        rec.people = [n for n in rec.people if not _NOT_A_NAME.match(n.strip())]
        rec.due_phrase = fix_typos(rec.due_phrase) if rec.due_phrase else rec.due_phrase
        # a date the user never said is never kept as a due date
        if rec.due_phrase and not _stated(rec.due_phrase, utterance):
            rec.due_phrase = None
        kind = normalize_kind(rec.kind)
        if rec.collection is not None or kind in list_kinds:
            continue
        if (rec.attributes or {}).get("context"):    # a waiting-for-a-context task (route/context.py)
            continue
        tasky = kind in _TASK_KINDS
        if cue and (tasky or rec.status is not None):
            continue
        if not tasky and rec.status is None:
            # something that already happened is never due: its date is when
            if past and rec.due_phrase:
                rec.when_phrase = rec.when_phrase or rec.due_phrase
                rec.due_phrase = None
            # a fact: drop a "today" etc. the user never said (an event keeps
            # its implicit "now": "dinner with Nadia" happened today)
            if (kind == "note" and not past and rec.when_phrase
                    and not _stated(rec.when_phrase, utterance)):
                rec.when_phrase = None
            continue
        # not a to-do: a fact or an event
        if tasky:
            rec.kind = "event" if (past or rec.status == "done") else "note"
        rec.status = None
        if rec.due_phrase and not rec.when_phrase:
            rec.when_phrase = rec.due_phrase
        rec.due_phrase = None
        if not past and rec.when_phrase and not _stated(rec.when_phrase, utterance):
            rec.when_phrase = None
        if not rec.recurrence_phrase or not _FUTURE_TIME.search(utterance):
            rec.recurrence_phrase = None
    return result
