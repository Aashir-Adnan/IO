from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import or_, select

from io_assistant import cancel
from io_assistant.backend.embed import Embedder
from io_assistant.backend.factory import build_backend
from io_assistant.config import Config
from io_assistant.db import models as m
from io_assistant.decide.planner import DecidePlanner
from io_assistant.extract.ack_template import ack_text
from io_assistant.files.aliases import ORGANISE_VERBS
from io_assistant.models_domain import ExtractionResult, Intent, Plan, Step
from io_assistant.orchestrator_cards import query_cards, store_cards
from io_assistant.persist.writer import PersistError, PersistResult, persist_store
from io_assistant.progress import emit as _emit
from io_assistant.cache import Caches
from io_assistant.query.pipeline import QueryPipeline
from io_assistant.resolve.resolver import EntityResolver
from io_assistant.resolve.dates import local_now, to_local
from io_assistant.faces.store import person_has_cluster as _person_has_cluster
from io_assistant.namefix import NameFixMixin
from io_assistant.resolve import names as _names
from io_assistant.resolve.spelling import parse_spelling
from io_assistant.smalltalk import smalltalk_reply
from io_assistant.warmth import Warmth, eligible as _warm_ok, owner_first_name

__all__ = ["HandleResult", "Orchestrator", "PendingAgent", "PendingComplete",
           "PendingAliasGuess", "PendingConfirmDone", "PendingContextDone", "PendingQueue", "PendingStore"]

# --- web-answers routing pre-check (regex, no model) -------------------------
# A strong web signal AND no first-person reference (which would make it a
# question about the user's own life/notes). The `web` decide-action catches
# anything these miss.
_WEB_NEWS = re.compile(
    r"\b(news|headlines?|breaking)\b|what'?s happening|what is happening"
    r"|latest (on|about|from|news)", re.I,
)
_WEB_FACT = re.compile(
    r"\bprice of\b|\bexchange rate\b|how much (is|are|does|do)\b"
    r"|\b(stock|share) price\b|\bweather (in|for|today|tomorrow|this)\b"
    r"|\bwho won\b|\b(usd|eur|gbp|pkr|inr|btc|eth)\b.{0,20}\bto\b"
    r"|\bcurrent(ly)?\b.{0,30}\b(price|rate|value|cost)\b"
    r"|\bhow'?s the (weather|market|traffic)\b", re.I,
)
# General-knowledge question shapes (how tall / far / old…, the capital of…,
# who wrote / invented…). Only used when the question names no known
# person / place / item, no file, and no first person: those go to memory or
# the files path instead.
_WEB_GK = re.compile(
    r"^\s*how\s+(?:tall|big|large|far|old|long|deep|high|wide|heavy|fast|hot|cold"
    r"|many|much)\b"
    r"|^\s*what(?:'s|\s+is|\s+are|\s+was|\s+were)\s+the\s+(?:capital|population"
    r"|currency|height|length|distance|area|size|age|meaning|definition|origin|speed"
    r"|weight|depth|temperature|time\s*zone|official\s+language|national|tallest"
    r"|largest|biggest|longest|highest|smallest|oldest|deepest|fastest|richest"
    r"|best[- ]selling)\b"
    r"|^\s*who\s+(?:wrote|invented|discovered|founded|painted|directed|composed"
    r"|created|designed|sang|built|owns|runs|leads|killed|won)\b"
    r"|^\s*who(?:'s|\s+is|\s+was)\s+the\s+(?:ceo|president|prime\s+minister|founder"
    r"|author|king|queen|leader|chancellor|richest|first|last|current)\b"
    r"|^\s*when\s+(?:was|were|did|is)\b.*\b(?:born|invented|founded|built|discovered"
    r"|released|die|died|start|started|end|ended|happen|happened|signed|launched)\b"
    r"|^\s*what\s+does\s+[\w'-]+\s+mean\b|^\s*define\s+\w",
    re.I,
)
_WEB_FILEISH = re.compile(
    r"\b(?:files?|folders?|director(?:y|ies)|downloads|desktop|documents?|photos?)\b"
    r"|\.\w{2,4}\b", re.I,
)
_WEB_LIVE = re.compile(
    r"\b(?:today|tonight|tomorrow|now|currently|right now|latest|recent(?:ly)?|last night|yesterday"
    r"|this (?:week|month|year|season)|price|rate|weather|score)\b", re.I)
_WEB_PERSONAL = re.compile(r"\b(my|mine|i|i'?m|i'?ve|we|we'?ve|our|us)\b", re.I)
_WEB_TRACK = re.compile(
    r"\b(track|keep an eye on|keep track of|watch|monitor|start following)\b", re.I,
)
_WEB_DELTA = re.compile(
    r"\b(vs|versus|compared? (to|with)|change[ds]?|difference|since)\b"
    r"|\byesterday\b|\blast week\b|\bthis week\b|\bmove[ds]?\b", re.I,
)


# --- task-completion routing pre-check (regex, no model) ---------------------
# "I finished X" / "mark X done" / "cancel X" are *state changes* on a task the
# user already told IO about, not new notes. These only decide that a turn is a
# completion; tasks/complete.py picks the row (deterministic, no model). The
# phrasings these deliberately miss are caught by the `complete_record`
# capability in *combined* decide mode; split mode (the default on a local
# light profile) has no action steps yet, so there they fall through to store.
_DONE_VERB = (r"finished|completed|did|done with|wrapped up|took care of|"
              r"knocked out|sorted out|handled|dealt with")
# Consuming a list item ("I watched X", "I read X") closes it — watchlist and
# reading-list titles are proper names, so no definite article is required.
# These need an explicit "I": a bare "read the report" / "play the song" is a
# request. A miss in close_record falls through to the store path, so a wrong
# guess costs nothing but one lexical SELECT.
_MEDIA_VERB = r"watched|read|listened\s+to|played|visited"
_MEDIA_DONE = r"(?:finished|completed)\s+(?:watching|reading|listening\s+to|playing)"
_MARK_VERB = r"mark(?:ed)?|set|check(?:ed)?|tick(?:ed)?|cross(?:ed)?|scratch(?:ed)?"
_DROP_VERB = r"cancel(?:l?ed)?|drop(?:ped)?|scrap(?:ped)?|skip(?:ped)?|forget"
# "I", "I've"/"ive", "I have", "I'm"/"im" (+ "just"); straight or curly apostrophe.
_I_SUBJ = r"(?:i(?:['\u2019]?ve|['\u2019]?m|\s+have)?\s+(?:just\s+)?)"
_I_PREFIX = rf"{_I_SUBJ}?"
# A completion refers to something IO already knows about, so the object has to
# be definite: "I finished the report" closes a task, "I finished a book last
# night" is new information and belongs to the planner.
# "how do I ...", "how to ...", "what's the command ...": the user wants the
# way to do something themselves. IO explains (one `explain` call); it never
# runs the thing and never sends this to the file agent. Questions that are
# about the user's own files/memory are left to their own routes.
_HOWTO = re.compile(
    r"^\W*(?:(?:ok|okay|so|and|then|but)\W+)?(?:"
    r"how\s+(?:do|can|could|should|would|to)\b"
    r"|(?:what(?:'s|\s+is|s)|which)\s+(?:the\s+)?(?:\w+\s+)?(?:command|commands|syntax|flag)\b"
    r"|what\s+command\b|whats\s+the\s+command\b)", re.I)
_HOWTO_OWN = re.compile(
    r"\b(?:files?|folders?|director(?:y|ies)|documents?|notes?|lease|invoice|"
    r"tasks?|reminders?|e-?mails?|gmail|photos?|gallery|memory|remember|my\s+\w*\s*(?:list|calendar))\b", re.I)
_CANNED_REFUSAL = re.compile(
    r"\b(?:cannot|can't|can not|unable to)\b.{0,200}?"
    r"(?:not accessible|requires|task cannot be completed|not (?:possible|supported)|"
    r"don't have (?:a )?(?:tool|access)|file operations)"
    r"|\btask cannot be completed\b", re.I | re.S)


# a question about the user's own life: memory answers it even with no rows
# ("I don't have that yet"); a bare request with no rows may be file work
_MEMORY_QUESTION = re.compile(
    r"^\W*(?:who|whom|whose|what|when|where|which|how\s+(?:many|much|long|old|often)|"
    r"do\s+i|did\s+i|am\s+i|have\s+i|i\s+was\s+wondering|can\s+you\s+tell|tell\s+me|"
    r"is|are|was|were|does)\b|\?\s*$", re.I)
_TYPED_FILE = re.compile(
    r"(?:\.?\b(?:zip|pdf|csv|tar|tar\.gz|tgz|gz|iso|png|jpe?g|gif|mp[34]|txt|docx?|xlsx?|"
    r"json|log|md|py|sh|html?)\s+files?\b|\S+\.\w{2,4}\s+files?\b)", re.I)


from io_assistant.route.store_precheck import POLITE_ASK as _POLITE_ASK  # noqa: E402

_ASKS_TO_WRITE = re.compile(
    rf"^\W*(?:{_POLITE_ASK}|please\s+)"
    r"(?:add|put|pop|set|create|make|note|save|remember|remind|log|track|schedule|book|write|jot|store|keep|list|"
    r"mark|tick|move|change|delete|remove)\b"
    r"(?!\s+(?:me\s+)?(?:what|when|where|who|whose|which|how|why|whether|if)\b)", re.I)
_Q_START = re.compile(r"^\W*(?:who|whom|whose|what|when|where|which|why|how|is|are|was|were|do|does|did|"
                      r"can|could|should|would|will|have|has|am)\b", re.I)


# A question about the world, not the user's records: answered from the model's
# general knowledge (the one `explain` call). Matched on the last clause, so
# "I've been dizzy lately, what could cause that?" counts.
_GENERAL_Q = re.compile(
    r"^\W*(?:(?:and|so|ok(?:ay)?|but|also|quick\s+question)[,\s]+)?(?:"
    r"why\b|what\s+happens\s+(?:if|when)\b|what(?:'s|\s+is)\s+the\s+\w+\s+(?:word|term|name|translation)\s+for\b"
    r"|how\s+do\s+you\s+say\b|what\s+does\s+.+?\s+mean\b|what(?:'s|\s+is|\s+are)\s+(?:a|an)\s+\w"
    r"|who\s+(?:invented|wrote|discovered|painted|founded|composed|directed|built)\b"
    r"|how\s+does\b|how\s+do\s+(?:you|they|plants|birds|bees|planes|people)\b|explain\b|define\b"
    r"|is\s+it\s+(?:safe|bad|ok|okay|healthy|normal|dangerous|legal)\s+to\b"
    r"|what(?:'s|\s+is)\s+the\s+(?:best|easiest|quickest|fastest|safest|cheapest|right)\s+way\s+to\b"
    r"|how\s+(?:can|do|should|would)\s+i\s+(?:tell|know|avoid|stop|prevent|fix|get\s+rid|clean|remove|treat|deal|cope|"
    r"make|cook|learn|improve|spot|protect|choose|pick|calm|sleep|reduce)\b"
    r"|what\s+should\s+i\s+do\s+(?:if|when)\b|is\s+there\s+a\s+way\s+to\b|what\s+(?:could|might|can)\s+cause\b"
    r"|what\s+causes\b|what(?:'s|\s+is)\s+the\s+difference\s+between\b|tips?\s+(?:for|on)\b)", re.I)
# about the user's own records: memory answers it, even in a general form
_OWN_DATA = re.compile(r"\b(?:my|our)\s+(?:list|lists|notes?|tasks?|reminders?|records?|calendar|diary|memory|plans?)\b"
                       r"|\b(?:did|have|do)\s+i\s+(?:say|tell|note|save|add|write|mention|store)\b", re.I)


# "what's on Monday?", "anything due tomorrow?": the user's own schedule, never a general answer
_SCHEDULE_Q = re.compile(
    r"\bwhat(?:'s|\s+is|\s+are|s|\s+else\s+is)\s+(?:on|happening|planned|scheduled|due|coming\s+up|left)\b"
    r"|\b(?:anything|something|stuff|what)\s+(?:else\s+)?(?:on|due|planned|happening|scheduled|coming\s+up)\b", re.I)


def _general_question(text: str, known_entity: bool) -> bool:
    t = (text or "").strip()
    last = re.split(r"(?<=[.!?,;])\s+", t)[-1]
    return bool(_GENERAL_Q.match(last) or _GENERAL_Q.match(t)) and not known_entity and not (
        _OWN_DATA.search(t) or _WEB_NEWS.search(t) or _WEB_LIVE.search(t))


def _about_person(session, name: str) -> str:
    """What IO knows about a person, as words an answer to "which Dan?" can
    match ("the one from work", "the college friend"): notes, aliases, and the
    titles/domains of records linked to them."""
    p = session.execute(select(m.Person).where(m.Person.canonical_name == name)).scalars().first()
    if p is None:
        return ""
    rows = session.execute(
        select(m.Record.title, m.Record.domain).join(m.RecordPerson, m.RecordPerson.record_id == m.Record.id)
        .where(m.RecordPerson.person_id == p.id).limit(20)).all()
    return " ".join([p.notes or "", *(p.aliases or []), *(f"{t} {d or ''}" for t, d in rows)])


def _is_question_turn(text: str) -> bool:
    """The message asks something (its last sentence is a question) and is
    not a polite request to write ("can you add milk to the list?")."""
    from io_assistant.route.store_precheck import strip_tag
    t = strip_tag(text or "")       # "..., okay?" asks for agreement, not information
    if not t or _ASKS_TO_WRITE.search(t):
        return False
    last = re.split(r"(?<=[.!])\s+", t)[-1]
    return t.endswith("?") or bool(_Q_START.match(last))


# a first-person statement ("I'm off to ...", "we have ..."): something to keep, not to look up
_FIRST_PERSON = re.compile(r"^\W*(?:(?:so|ok(?:ay)?|well|just)[\s,]+)*(?:i|i'?m|im|i'?ve|i'?ll|i'?d|we|we'?re|we'?ve|we'?ll|my|our)\b", re.I)
# a query step that asks for something even without a question mark
_ASKS_FOR = re.compile(r"^\W*(?:tell|show|list|give|read|find|search|look|count|summari[sz]e|get|check|remind|what|"
                       r"who|when|where|which|how|why)\b", re.I)


def _statement_offer(text: str) -> str | None:
    """A first-person statement memory had nothing for: the save to offer."""
    from io_assistant.route.store_precheck import strip_tag
    t = strip_tag(text or "")
    if _is_question_turn(t) or not _FIRST_PERSON.match(t) or len(t.split()) < 3:
        return None
    return f"Remember that {t}"


def _howto_question(text: str) -> bool:
    t = (text or "").strip()
    # "how do I unzip a tar.gz file": the file type is the topic, not the user's files
    return bool(_HOWTO.match(t)) and not _HOWTO_OWN.search(_TYPED_FILE.sub("", t))


_DEFINITE = r"(?:the|my|our|that|this|those|these|it|them|him|her)\b"

_ALREADY_DONE = r"i\s+(?:already|just|finally)\s+\w+"
_DROP_IT = (r"[,;]?\s*(?:(?:you\s+can|please|go\s+ahead\s+and)\s+)?"
            r"(?:drop|remove|cross\s+off|delete|forget|clear)\s+(?:it|that)")
_ALREADY_DROP = re.compile(rf"^\s*{_ALREADY_DONE}\s+.*{_DROP_IT}\s*$", re.I)
_COMPLETE_DONE = re.compile(
    rf"^\s*{_I_PREFIX}(?:{_DONE_VERB})\s+(?:up\s+|off\s+|with\s+)?{_DEFINITE}"
    rf"|^\s*(?:{_I_SUBJ}(?:{_MEDIA_VERB})|{_I_PREFIX}{_MEDIA_DONE})\s+"
    r"(?!(?:a|an|some|another|that|about)\b)\w"
    rf"|^\s*(?:i\s+)?(?:{_MARK_VERB})\b.*\b(?:done|complete|completed|finished|off)\b"
    r"|^\s*(?:that'?s|it'?s|this is|those are)\s+(?:all\s+)?"
    r"(?:done|finished|handled|sorted|taken care of)\b"
    rf"|^\s*{_ALREADY_DONE}\s+(?:for\s+)?{_DEFINITE}.*{_DROP_IT}\s*$",
    re.I,
)
_OFF_LIST = (r"(?:take|remove|delete|clear|get)\s+(?P<x>.+?)\s+(?:off|from|out\s+of)\s+"
             r"(?:the|my|our)\s+(?:[\w-]+\s+){0,2}?(?:list|to-?do)s?\s*[.!]*$")
_COMPLETE_DROP = re.compile(
    rf"^\s*{_OFF_LIST}"
    rf"|^\s*(?:{_DROP_VERB})\s+(?:about\s+)?(?!it\b|that\s*$)"
    rf"(?:{_DEFINITE})\s*[\w'-]{{2,}}"
    r"|^\s*never\s?mind\s+(?:the|that|my|about)\b"
    r"|^\s*(?:i\s+)?(?:don'?t|do not)\s+need\s+to\b"
    r"|^\s*(?:i'?m\s+)?not\s+doing\b",
    re.I,
)
# A question about tasks ("did I finish X?", "what's still open?") is never a
# completion — this wins over the two above.
_COMPLETE_QUESTION = re.compile(
    r"^\s*(?:did|have|has|is|are|was|were|do|does|can|could|will|would|should|"
    r"when|what|why|how|which|who|where|any)\b"
    r"|\?\s*$",
    re.I,
)
# Reduce an utterance to the bit that names the task, so the lexical match in
# close_record isn't skewed by the completion verb itself.
_COMPLETE_STRIP = re.compile(
    rf"^\s*{_I_PREFIX}(?:{_MEDIA_DONE}|{_DONE_VERB}|{_MEDIA_VERB}|{_MARK_VERB}|{_DROP_VERB})\s+"
    r"(?:off\s+|about\s+)?",
    re.I,
)
_COMPLETE_TAIL = re.compile(
    # whitespace (not just \b) before the word: "the write-off" keeps its "-off"
    r"(?:^|[\s,]+)(?:as\s+)?(?:done|complete|completed|finished|off)\b"
    r"(?:\s+(?:the|my)\s+(?:list|to-?do(?:\s+list)?))?[\s.!]*$",
    re.I,
)
# Beyond this, an utterance is prose that merely mentions finishing something;
# leave it to the planner rather than eating a note.
_COMPLETE_MAX_WORDS = 12

# --- speculative-completion guard (regex, no model) ---------------------------
# `_speculative_complete` fuzzy-matches the whole utterance against open task
# titles to catch a past-tense restatement ("I called the dentist") that the
# regex precheck misses. A new task that *names* an open one ("note a task:
# call mum about christmas" vs "Call mum") matches just as well, so any
# utterance about new or future work skips the check entirely and stores.
_SPEC_NEW_WORK = re.compile(
    r"\b(?:note|notes|add|create|remind|reminder|remember|task|tasks)\b"
    r"|\bto-?\s?dos?\b",
    re.I,
)
_SPEC_MODAL = re.compile(
    r"\b(?:need|needs|have|has|got|want|wants|going|plan|planning|ought|"
    r"supposed|meant)\s+to\b"
    r"|\b(?:gotta|gonna|wanna|hafta|should|shall|must|will|would like to)\b"
    r"|\b\w+'ll\b",
    re.I,
)
_WEEKDAY = (r"(?:mon|tue|tues|wed|wednes|thu|thur|thurs|fri|sat|satur|sun)"
            r"(?:day)?")
_MONTH = (r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*")
_SPEC_FUTURE = re.compile(
    r"\b(?:tomorrow|tmrw|tonight|later|soon|upcoming|someday|eventually)\b"
    rf"|\bnext\s+(?:week|month|year|time|weekend|{_WEEKDAY})\b"
    rf"|\bon\s+(?:the\s+)?(?:{_WEEKDAY}|\d{{1,2}}(?:st|nd|rd|th)?|{_MONTH})\b"
    rf"|\bby\s+(?:the\s+)?(?:\d|{_WEEKDAY}\b|{_MONTH}\b|tomorrow|tonight|"
    r"next|end|eod|eow|noon|midnight|then)"
    r"|\bin\s+(?:a|an|\d+|a\s+few|a\s+couple(?:\s+of)?)\s+"
    r"(?:min(?:ute)?s?|hours?|days?|weeks?|months?|years?)\b"
    r"|\bthis\s+(?:evening|afternoon|weekend)\b",
    re.I,
)


# "Put oranges on the list" / "Call my mom for me" are requests, not reports:
# a report has a past-tense verb (-ed or a common irregular) or a "just/already".
_SPEC_PAST = re.compile(
    r"\b\w{3,}ed\b|\b(?:bought|paid|sent|made|took|got|gave|went|did|done|had|ran|wrote|"
    r"found|left|met|saw|sold|built|brought|fixed|caught|cooked|spoke|taught|won|"
    r"just|already|finally)\b", re.I)


def _speculative_guard(text: str) -> bool:
    """True when the utterance is about new or future work, so the
    speculative completion check must not run. Deterministic, no model."""
    t = (text or "").strip()
    return bool(_SPEC_NEW_WORK.search(t) or _SPEC_MODAL.search(t)
                or _SPEC_FUTURE.search(t))


def _first_word(s: str) -> str:
    m_ = re.match(r"\s*([a-z']+)", (s or "").lower())
    return m_.group(1) if m_ else ""


def _restates_task_verb(text: str, rows) -> bool:
    """'buy groceries for the party' vs open 'Buy groceries': the message opens
    with the task's own verb, unchanged — an instruction, not a report that
    it's done (that would be 'bought groceries')."""
    head = _first_word(text)
    return bool(head) and any(_first_word(r.title) == head for r in rows)


# A reply to "Did you finish X?". Anything not clearly yes stores the note.
_CONFIRM_YES = re.compile(
    r"^\s*(?:y|yes|yeah|yea|yep|yup|ya|sure|correct|right|done|i did|did|"
    r"ok|okay|affirmative|definitely|absolutely)\b", re.I)
_CONFIRM_NO = re.compile(r"^\s*(?:n|no|nope|nah|not|none|neither|never)\b", re.I)


# --- compound messages (one model call, gated deterministically) -------------
# "I need to buy groceries for the party and I called mom today" holds two
# things. `_may_be_compound` decides — no model — whether a message could; only
# then `Backend.split_message` rewrites it into self-contained parts, which
# `_split_is_faithful` checks, and each part runs the normal per-utterance path.
_COMPOUND_MIN_WORDS = 7
_COMPOUND_MARKER = re.compile(
    r"\b(?:and|then|also|plus)\b|;|[.,!?](?=\s+\S)", re.I)
_COMPOUND_MAX_PARTS = 6
_SPLIT_MAX_NEW_WORDS = 2      # a rewritten part may add this many words...
_SPLIT_MIN_COVERAGE = 0.8     # ...and the parts must keep this much of the message
# not counted as dropped content: joining words, and the pronouns a part is
# meant to replace with what they refer to
_SPLIT_GLUE = frozenset({"and", "then", "also", "plus", "the", "a", "an",
                         "her", "him", "his", "hers", "she", "they", "them",
                         "their", "its", "this", "that", "there"})


def _may_be_compound(text: str) -> bool:
    """Could this message hold more than one request? Short messages and
    single clauses can't — they never cost a split call."""
    t = (text or "").strip()
    if _ALREADY_DROP.match(t):      # "I already paid X, you can drop it" is one request
        return False
    return (len(t.split()) >= _COMPOUND_MIN_WORDS
            and bool(_COMPOUND_MARKER.search(t)))


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (s or "").lower())


def _split_is_faithful(text: str, parts: list[str]) -> bool:
    """The model only splits and carries context across: every part's words
    must come from the message (a couple of glue words allowed), and the parts
    together must keep the message's words. Pure Python."""
    if not parts or len(parts) > _COMPOUND_MAX_PARTS:
        return False
    vocab = set(_words(text))
    for part in parts:
        if len([w for w in _words(part) if w not in vocab]) > _SPLIT_MAX_NEW_WORDS:
            return False
    content = [w for w in _words(text) if len(w) > 2 and w not in _SPLIT_GLUE]
    if not content:
        return True
    kept = set().union(*(_words(p) for p in parts))
    return sum(w in kept for w in content) / len(content) >= _SPLIT_MIN_COVERAGE


def _join_messages(msgs: list[str]) -> str:
    msgs = [x.strip() for x in msgs if x and x.strip()]
    sep = "\n\n" if any("\n" in x for x in msgs) else " "
    return sep.join(msgs)


# While a compound turn runs, the id of its one stored Utterance (the full
# message): every part logs to it and its records point at it.
from contextvars import ContextVar  # noqa: E402

_COMPOUND_UTT: ContextVar[int | None] = ContextVar("io_compound_utt", default=None)


_ORDINAL_WORDS = (
    (r"first|1st|top", 1),
    (r"second|2nd", 2),
    (r"third|3rd", 3),
)


@dataclass(frozen=True)
class _NoOpenMatch:
    """_try_complete found no open task: store the turn as news instead."""
    utterance_id: int


def _completion_phrase(text: str) -> str:
    """The task-naming part of a completion utterance ('mark the dentist thing
    done' -> 'the dentist thing'). Falls back to the raw text."""
    off = re.match(rf"\s*{_OFF_LIST}", text or "", re.I)
    if off:          # "take the eggs off my shopping list" -> "eggs"
        return re.sub(r"^(?:the|my|our|some)\s+", "", off["x"].strip(), flags=re.I)
    if re.search(rf"{_DROP_IT}\s*$", text or "", re.I):    # "I already paid X, you can drop it"
        text = re.sub(rf"{_DROP_IT}\s*$", "", text, flags=re.I)
        text = re.sub(rf"^\s*{_ALREADY_DONE}\s+(?:for\s+)?(?={_DEFINITE})", "",
                      text, flags=re.I)
    phrase = _COMPLETE_STRIP.sub("", text)
    phrase = _COMPLETE_TAIL.sub("", phrase).strip(" .!,").strip()
    return phrase or (text or "").strip()


def _pick_candidate(reply: str, rows: list):
    """Which of the gated candidates the reply means — ordinal first, then a
    lexical match on the titles. Pure Python; the model never picks."""
    from rapidfuzz import fuzz

    t = (reply or "").strip().lower()
    if not t or not rows:
        return None
    for pattern, n in _ORDINAL_WORDS:
        if re.search(rf"\b(?:{pattern})\b", t) and 1 <= n <= len(rows):
            return rows[n - 1]
    if re.search(r"\b(?:last|bottom)\b", t):
        return rows[-1]
    digit = re.search(r"\b([1-9])\b", t)
    if digit and 1 <= int(digit.group(1)) <= len(rows):
        return rows[int(digit.group(1)) - 1]
    scored = sorted(((fuzz.WRatio(t, r.title), r) for r in rows),
                    key=lambda x: x[0], reverse=True)
    clear = len(scored) == 1 or scored[0][0] - scored[1][0] >= 5
    if scored[0][0] >= 60 and clear:
        return scored[0][1]
    return None


def session_now(session) -> datetime:
    """Seam so a later test can freeze 'now' for a gated completion reply."""
    return local_now()


def _status_card(record):
    from io_assistant.models_domain import RecordCard

    return RecordCard(record_id=record.id, kind=record.kind, domain=record.domain,
                      title=record.title, when=record.occurred_at,
                      due=record.due_at, status=record.status)


def _closed_message(target: str, record) -> str:
    verb = "Marked done" if target == "done" else "Dropped"
    return f"{verb}: {record.title}."


def _numbered(rows) -> str:
    return "\n".join(f"{i + 1}. {r.title}" for i, r in enumerate(rows))


def _phrase_reading(d: dict, *, want_delta: bool) -> str:
    """Template a tracker reading. Pure — no model."""
    unit = (" " + d["unit"]) if d.get("unit") else ""
    when = "" if d.get("is_today") else " (as of my last check)"
    base = f"{d['label']} is {d['current_raw']}{unit}{when}."
    prior = d.get("prior")
    if not want_delta or not prior or prior.get("raw") is None:
        return base
    chg = d.get("change")
    if isinstance(chg, (int, float)) and chg != 0:
        direction = "up" if chg > 0 else "down"
        pct = d.get("pct")
        pct_bit = f" ({pct:+.2f}%)" if isinstance(pct, (int, float)) else ""
        return (f"{base} That's {direction} {abs(chg):g}{unit}{pct_bit} "
                f"from {prior['raw']}{unit} previously.")
    if isinstance(chg, (int, float)) and chg == 0:
        return f"{base} Unchanged from {prior['raw']}{unit} previously."
    return f"{base} Previously {prior['raw']}{unit}."


@dataclass
class PendingStore:
    """A gated store held for replay, so confirming re-uses the *same*
    utterance and the *same* extraction instead of re-running the LLM."""

    utterance_id: int
    extraction: ExtractionResult
    text: str
    source: str
    captured_at: datetime


@dataclass
class PendingComplete:
    """A completion that needs the user to pick which open task they mean."""

    candidate_ids: list[int]
    target_status: str   # "done" | "dropped"


@dataclass
class PendingContextDone:
    """"Back from groceries": offered to tick off what was waiting on that
    context. Yes closes them all; anything else leaves them open."""

    candidate_ids: list[int]
    label: str


@dataclass
class PendingAliasGuess:
    """"Is Meijer where you get groceries?": yes remembers it as an alias of that
    context and shows what's waiting; no changes nothing."""

    alias: str
    key: str
    label: str
    ids: list[int]


@dataclass
class PendingConfirmDone:
    """The speculative check thinks this store turn reports a task done, and
    asked "Did you finish X?". Yes closes it; anything else stores the
    original utterance exactly as if the check had never fired. The field is
    `utterance_text`, not `text`: the service replays a pending's `.text` as
    the turn's input, and here the reply ("yes"/"no") must be the input."""

    candidate_ids: list[int]
    utterance_id: int
    extraction: ExtractionResult
    utterance_text: str
    source: str
    captured_at: datetime


@dataclass
class PendingQueue:
    """A compound turn left more than one question: `head` is asked now, each
    of `queued` (HandleResults whose `.pending` is set) after the one before
    is answered. One gate per reply, in part order."""

    head: object
    queued: list


@dataclass
class PendingAgent:
    """An agent run paused on a folder grant. Holds the live loop and its own
    session (audit rows) until the user answers in chat."""

    loop: object
    session: object
    # a deterministic run (no model) phrases its own answer: finish(loop) -> str
    finish: object = None


from io_assistant.mail.turn import PendingMail  # noqa: E402
from io_assistant.conversation.pending import (  # noqa: E402
    Candidate, PendingQuestion, match_answer, numbered_lines)
from io_assistant.conversation.manager import for_call as _for_call  # noqa: E402
from io_assistant.drive.turn import PendingDrive  # noqa: E402


@dataclass
class HandleResult:
    intent: Intent
    stored: PersistResult | None
    message: str
    pending: PendingStore | PendingComplete | PendingAgent | PendingConfirmDone | None = None
    cards: list = field(default_factory=list)
    intent_kind: str = "unknown"   # answer | ack | gate | unknown | error
    shape: str = "text"
    # the file index couldn't satisfy this (folder not found / no hits):
    # the agent may take it instead
    miss: bool = False
    # Which gate, so the UI can label its buttons: "confirm_done" is the
    # yes/no "Did you finish X?" — its "no" must reach the server (it files
    # the note), unlike a store gate's "Rephrase" which just dismisses.
    gate_kind: str | None = None
    # IO asked a question and keeps the request open: the next message is
    # first tried as the answer (conversation/pending.py). Persisted on the chat.
    ask: PendingQuestion | None = None
    # what a continued request just decided ("opened /x") -> the chat summary
    decision: str | None = None
    # answered from the cache: no model was called (the UI may show it as instant)
    cached: bool = False


# the agent's tool steps, as chat progress (drives Nexus: reading = researching)
from io_assistant.agent.tools import READ_TOOLS as _READ_SPECS  # noqa: E402

_AGENT_READS = {t.name for t in _READ_SPECS}
_YES = re.compile(r"^\s*(y|yes|yeah|yep|sure|ok|okay|allow|go ahead|do it)\b", re.I)
_ALWAYS = re.compile(r"^\s*(always|always allow|allow always|yes,? always|every time)\b", re.I)


def _tilde(s: str) -> str:
    home = str(Path.home())
    return str(s).replace(home + "/", "~/").replace(home, "~") if home not in ("", "/") else str(s)


def _folder_not_one(res, verb: str, *, handler: str = "", original: str = "",
                    args: dict | None = None, where: list[str] | None = None):
    """Reply when a spoken folder name didn't resolve to exactly one folder.
    Several: list them to pick from, and keep the request open as a pending
    question — "the second one" then opens it. None: closest names first; a
    direct path is only the last suggestion. Returns (text, ask-or-None)."""
    if res.kind == "many":
        cands = [Candidate(str(i), f"{p.name} ({p.parent})", {"path": str(p)})
                 for i, p in enumerate(res.candidates, 1)]
        lines = "\n".join(f"{i}. {p}" for i, p in enumerate(res.candidates, 1))
        text = (f"I found {len(res.candidates)} folders with that name — which one?\n"
                f"{lines}\nTell me the number, or say “the second one”.")
        ask = (PendingQuestion(handler=handler, original=original, question=text,
                               candidates=cands, args=dict(args or {}))
               if handler else None)
        return text, ask
    looked = (f"in {_listing(where)} (three levels down)" if where
              else "in the places I can look (three levels down)")
    more = ("If it's somewhere else, give me its path, or say "
            "“remember <path>” to add a folder I can look in.")
    if res.suggestions:
        names = ", ".join(f"{p.name} ({_tilde(p.parent)})" for p in res.suggestions)
        text = f"I couldn't find a folder with that name {looked}. Closest: {names}. {more}"
        cands = [Candidate(str(i), f"{p.name} ({p.parent})", {"path": str(p)})
                 for i, p in enumerate(res.suggestions, 1)]
        ask = (PendingQuestion(handler=handler, original=original, question=text,
                               candidates=cands, args=dict(args or {}))
               if handler else None)
        return text, ask
    return f"I couldn't find a folder with that name {looked}. {more}", None


_OPEN_IT = re.compile(r"\b(?:open|pull|bring|show)\b", re.I)


def _listing(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


@contextlib.contextmanager
def _closing_on_stop(session):
    """An agent run has its own session (a paused run outlives the turn): a
    Stop keeps its audit rows and closes it, so nothing stays open."""
    try:
        yield
    except cancel.TurnCancelled:
        try:
            session.commit()
        finally:
            session.close()
        raise


_names.person_has_faces = _person_has_cluster


class Orchestrator(NameFixMixin):
    def __init__(self, config: Config, session_factory, backend=None):
        self._config = config
        self._warmth = Warmth(lambda: owner_first_name(self._config))
        self._session_factory = session_factory
        self._backend = backend if backend is not None else build_backend(config)
        self._embedder = Embedder(config)
        self.cache = Caches(config.cache)
        if hasattr(self._embedder, "use_cache"):
            self._embedder.use_cache(self.cache.embed if self.cache.embed.size else None)
        self._planner = DecidePlanner(self._backend, config, self.cache.route)
        self._query = QueryPipeline(self._backend, self._embedder, config.resolver,
                                    config.query, config.agent.num_ctx, cache=self.cache)
        from io_assistant.galaxy.themes import ThemeStore
        self._galaxy_themes = ThemeStore(config.ui.galaxy_themes)

        self._files = self._file_index = self._indexer = self._gate = None
        self._index_queue = None   # set by the service so _file_open defers indexing
        self.mail = None           # GmailConnector, set by the service (chat mail)
        self.drive = None          # DriveConnector, set by the service (Drive files)
        self._drive_turn = None
        self.coding = None         # HandoffManager (Claude Code handoff), set below / by the service
        self._coding_turn = None
        self._mail_turn = None
        if config.files.enabled:
            from io_assistant.files.paths import AccessGate
            from io_assistant.files.store import FileIndex
            from io_assistant.files.index import FileIndexer
            from io_assistant.files.search import FileSearcher

            self._gate = AccessGate(config.files)
            self._file_index = FileIndex(self._session_factory)
            self._indexer = FileIndexer(self._embedder, self._backend,
                                        config.files, config.resolver)
            self._files = FileSearcher(self._embedder, self._backend,
                                       config.files, config.resolver)

    def handle(
        self,
        text: str,
        *,
        source: str = "text",
        captured_at: datetime | None = None,
        confirmed: bool = False,
        pending: PendingStore | PendingComplete | PendingConfirmDone | None = None,
        history: str | None = None,
        on_progress=None,
        ask: PendingQuestion | None = None,
    ) -> HandleResult:
        """Acquire one session for the whole call, commit it (the verbatim
        utterance and any records), and always close it. A swallowed
        ``PersistError`` still returns normally, so the flushed utterance row
        is committed even when the write pass failed. ``history`` is the
        formatted recent-conversation string the service supplies; the CLI
        passes ``None``. ``on_progress(stage, detail)`` receives turn
        breadcrumbs (see io_assistant.progress)."""
        from io_assistant.progress import progress_to

        hit: list = []

        def tap(stage, detail=""):          # "Answer from cache" -> result.cached
            if stage == "Answer from cache":
                hit.append(1)
            if on_progress is not None:
                on_progress(stage, detail)

        with progress_to(tap):
            session = self._session_factory()
            try:
                result = self._handle_in_session(
                    session,
                    text,
                    source=source,
                    captured_at=captured_at,
                    confirmed=confirmed,
                    pending=pending,
                    history=history,
                    ask=ask,
                )
                result.cached = bool(hit) and result.intent == "query"
                if self._config.ui.warmth and _warm_ok(result):
                    result.message = self._warmth.warm(text, result.message)
                session.commit()
                return result
            except cancel.TurnCancelled:
                session.rollback()        # nothing of a stopped turn is kept
                return HandleResult("unknown", None, cancel.stopped_text(),
                                    intent_kind="answer")
            except Exception:
                session.rollback()
                raise
            finally:
                session.close()

    def _handle_in_session(
        self,
        session,
        text: str,
        *,
        source: str,
        captured_at: datetime | None,
        confirmed: bool,
        pending: PendingStore | PendingComplete | PendingConfirmDone | None,
        history: str | None = None,
        ask: PendingQuestion | None = None,
    ) -> HandleResult:
        if captured_at is None:
            captured_at = local_now()
        if ask is not None and pending is None:
            # the previous turn asked a question: is this its answer?
            continued = self._continue_ask(session, ask, text, history=history,
                                           source=source, captured_at=captured_at)
            if continued is not None:
                return continued
            # not an answer: the question is dropped, this is a new request
        if isinstance(pending, PendingQueue):
            res = self._handle_in_session(
                session, text, source=source, captured_at=captured_at,
                confirmed=confirmed, pending=pending.head, history=history)
            return self._next_queued(res, pending.queued)
        if isinstance(pending, PendingAgent):
            # Reply to "allow changes in <folder>?" — resume the paused run.
            always = bool(_ALWAYS.match(text or ""))
            approve = always or bool(_YES.match(text or ""))
            _emit("Working on your computer", "approved" if approve else "declined")
            with _closing_on_stop(pending.session):
                return self._agent_outcome(
                    pending.loop, pending.session,
                    pending.loop.resume(approve=approve, scope="always" if always else "task"),
                    finish=pending.finish)
        from io_assistant.coding.turn import PendingCodingChoice, PendingCodingMerge
        if isinstance(pending, (PendingCodingChoice, PendingCodingMerge)):
            _emit("Claude Code", "answer")
            return self._coding_result(self._coding_turn_obj().resolve(pending, text))
        if isinstance(pending, PendingMail):
            # Allow / Don't allow on a send, archive or mark-read — no model call.
            approve = bool(_YES.match(text or ""))
            _emit("Gmail", "approved" if approve else "declined")
            return self._mail_result(self._mail().resolve(pending, approve))
        if isinstance(pending, PendingDrive):
            # Allow / Don't allow on an upload — no model call.
            approve = bool(_YES.match(text or ""))
            _emit("Google Drive", "approved" if approve else "declined")
            return self._drive_result(self._drive_t().resolve(pending, approve))
        if isinstance(pending, PendingAliasGuess):
            if _YES.match(text or ""):
                from io_assistant.route import context as cx
                said = cx._remember_alias(session, pending.alias, pending.key, pending.label, captured_at)
                rows = [r for r in (session.get(m.Record, i) for i in pending.ids)
                        if r is not None and r.status == "open"]
                return self._say(session, text, said + "\n\n" + "\n".join(f"• {r.title}" for r in rows),
                                 marker="context_alias", source=source, captured_at=captured_at)
            if _CONFIRM_NO.match(text or ""):
                return self._say(session, text, "Okay, I won't count it.", marker="context_alias",
                                 source=source, captured_at=captured_at)
            pending = None
        if isinstance(pending, PendingContextDone):
            if _YES.match(text or ""):
                from io_assistant.tasks.complete import set_record_status
                rows = [r for r in (session.get(m.Record, i) for i in pending.candidate_ids)
                        if r is not None and r.status == "open"]
                for r in rows:
                    set_record_status(session, r, "done", session_now(session))
                session.flush()
                return self._say(session, text, f"Ticked off {len(rows)}: "
                                 + ", ".join(r.title for r in rows) + ".",
                                 marker="context_done", source=source, captured_at=captured_at)
            if _CONFIRM_NO.match(text or ""):
                return self._say(session, text, "Okay, I'll leave them open.",
                                 marker="context_done", source=source, captured_at=captured_at)
            pending = None                      # a new request: the offer lapses
        if isinstance(pending, (PendingComplete, PendingConfirmDone)) and self._leaves_gate(
                session, pending, text):
            # "what's left on my list?" instead of an answer: the gate is dropped
            # (nothing saved) and the question is answered
            pending = None
        elif isinstance(pending, PendingComplete):
            # Reply to a "which one do you mean?" gate — no Route, no Extract.
            return self._resolve_completion(session, pending, text)
        elif isinstance(pending, PendingConfirmDone):
            # Reply to "Did you finish X?" — no Route, no Extract.
            return self._resolve_confirm_done(session, pending, text,
                                              history=history)
        if pending is not None:
            # Replay of a gated store: no Route, no Extract, no new utterance.
            return self._store(
                session,
                text=pending.text,
                source=pending.source,
                captured_at=pending.captured_at,
                now=pending.captured_at,
                extraction=pending.extraction,
                confirmed=True,
                existing_utterance_id=pending.utterance_id,
                history=history,
            )

        inline: list = []
        if not confirmed:
            from io_assistant.wake.phrases import strip_wake
            text = strip_wake(text) or text      # "Hey IO, ..." by voice or typed
            from io_assistant.namefix import inline_corrections
            if parse_spelling(text) is None:     # "at a neice (al ameer)": the user fixed it inline
                text, inline = inline_corrections(text)
            if source == "voice":                # speech-to-text mangled a known name?
                text = self._repair_names(session, text, source=source,
                                          captured_at=captured_at, history=history)
                if not isinstance(text, str):
                    return text                  # "Did you mean X?"
        res = self._handle_fresh(session, text, source=source,
                                 captured_at=captured_at, now=captured_at,
                                 confirmed=confirmed, history=history)
        from io_assistant.route.context import is_plate_query, plate_block
        if res.intent in ("query", "unknown") and res.intent_kind != "gate" \
                and not confirmed and is_plate_query(text):
            if block := plate_block(session):        # "When you're at X: ..." (SQL, template)
                res.message = (block if res.message.startswith("I don't have anything")
                               else f"{res.message}\n\n{block}")
        return self._remember_inline(session, inline, res) if inline else res

    def _handle_fresh(self, session, text: str, *, source, captured_at, now,
                      confirmed: bool, history, split: bool = True) -> HandleResult:
        """One message (or one part of a compound message): deterministic
        prechecks, then the split gate, then plan + dispatch."""
        cancel.check()
        _emit("Understanding what you said")
        if not confirmed and split:
            from io_assistant import safety
            urgent = safety.emergency_reply(text)
            if urgent is not None:           # never a stored task, never a model call
                _emit("Emergency")
                return self._say(session, text, urgent, marker="emergency",
                                 source=source, captured_at=captured_at)
            relay = safety.relayed_instruction(text)
            if relay is not None:
                return self._say(session, text, relay, marker="injection",
                                 source=source, captured_at=captured_at)
            kept, dropped = safety.strip_override(safety.neutralise_templates(text))
            if dropped:
                if not kept.strip():
                    return self._say(session, text, safety.left_out(dropped, whole=True), marker="injection",
                                     source=source, captured_at=captured_at)
                res = self._handle_fresh(session, kept, source=source, captured_at=captured_at,
                                         now=now, confirmed=confirmed, history=history, split=split)
                res.message = f"{res.message} {safety.left_out(dropped)}".strip()
                return res
            text = kept
        # deterministic first: whole-message small talk is a template
        if not confirmed and (reply := smalltalk_reply(text)) is not None:
            return HandleResult("unknown", None, reply, intent_kind="answer")
        if not confirmed:
            from io_assistant.route.clock import tz_answer
            if (reply := tz_answer(text, now)) is not None:      # zoneinfo, no model
                return self._say(session, text, reply, marker="clock",
                                 source=source, captured_at=captured_at)
            from io_assistant.route.answers import answer as exact_answer
            if (reply := exact_answer(text, now)) is not None:   # arithmetic/units/dates in Python
                return self._say(session, text, reply, marker="answer",
                                 source=source, captured_at=captured_at)
            ctx = self._context_turn(session, text, now, source=source, captured_at=captured_at)
            if ctx is not None:              # "heading to the shops, anything to get?" (SQL + template)
                return ctx
        if not confirmed and split:
            guarded = self._guards(session, text, now, source=source,
                                   captured_at=captured_at, history=history)
            if guarded is not None:
                return guarded
        if not confirmed:
            restyle = self._galaxy_precheck(session, text)
            if restyle is not None:
                return restyle
        if not confirmed and self._config.files.enabled:
            seen = self._faces_precheck(session, text)
            if seen is not None:
                return seen
        if not confirmed and self._config.files.enabled and self._gate is not None:
            reg = self._register_precheck(session, text, source=source,
                                          captured_at=captured_at)
            if reg is not None:
                return reg
            opened = self._open_precheck(session, text, source=source,
                                         captured_at=captured_at)
            if opened is not None:
                return opened
        compound = split and not confirmed and _may_be_compound(text)
        completion = not confirmed and self._complete_precheck(text)
        from io_assistant.route.reminder import is_reminder_request
        from io_assistant.route.store_precheck import is_store_statement
        # a clear "remember that ..." / preference / reminder is a write: no
        # mail, Drive, web, file or recall precheck may take it
        store_first = not confirmed and (is_store_statement(text) or is_reminder_request(text))
        reuse_uid = None     # utterance a missed completion already flushed
        # A clear completion closes a task and ends the turn, so on a message
        # that may carry more it waits until the split has had its say.
        if completion and not compound:
            done = self._try_complete(session, text, now, source=source,
                                      captured_at=captured_at, fallthrough=True)
            if isinstance(done, _NoOpenMatch):
                reuse_uid = done.utterance_id
            elif done is not None:
                return done

        if self._config.coding.enabled and not confirmed and reuse_uid is None:
            reply = self._coding_turn_obj().precheck(text)
            if reply is not None:
                _emit("Claude Code", "handoff")
                self._log_utterance(session, text=text, source=source,
                                    captured_at=captured_at, resolved_intent="query",
                                    marker="coding")
                return self._coding_result(reply)

        if not confirmed and split and reuse_uid is None:
            fragged = self._fragment(session, text, now, history=history,
                                     source=source, captured_at=captured_at)
            if fragged is not None:
                return fragged

        if self.drive is not None and not confirmed and reuse_uid is None and not store_first:
            res = self._drive_precheck(session, text, source=source, captured_at=captured_at)
            if res is not None:
                return res

        if self.mail is not None and not confirmed and reuse_uid is None and not store_first:
            res = self._mail_precheck(session, text, now,
                                      source=source, captured_at=captured_at)
            if res is not None:
                return res

        from io_assistant.query.memory_route import find_known_entities

        entities = (find_known_entities(session, text)
                    if not confirmed and reuse_uid is None else [])
        web_kind = None if (reuse_uid or store_first) else self._web_precheck(
            text, known_entity=bool(entities))
        if web_kind == "track" and not confirmed:
            return self._action_track(session, {"label": text}, text=text)
        if web_kind in ("news", "fact") and not confirmed:
            res = self._run_web(
                session, text, web_kind, now,
                source=source, captured_at=captured_at,
            )
            if res is not None:
                return res
            # web couldn't help — fall through to normal planning

        if not confirmed and reuse_uid is None and self._gate is not None and not store_first:
            listed = self._list_folder(session, text)
            if listed is not None:
                return listed

        if not confirmed and reuse_uid is None and self._gate is not None:
            copied = self._copy_precheck(text, history)
            if copied is not None:
                return copied

        if not confirmed and reuse_uid is None and not store_first:
            known = self._known_query(session, text, now,
                                      source=source, captured_at=captured_at)
            if known is not None:
                return known

        if compound:
            parts = self._split(text)
            if len(parts) > 1:
                return self._handle_parts(session, text, parts, source=source,
                                          captured_at=captured_at, now=now,
                                          history=history)
            if completion:
                done = self._try_complete(session, text, now, source=source,
                                          captured_at=captured_at, fallthrough=True)
                if not isinstance(done, _NoOpenMatch):
                    return done
                reuse_uid = done.utterance_id

        # "everything I have on <name>" also covers the user's files and tags
        if not confirmed and reuse_uid is None and not store_first:
            gathered = self._everything_precheck(session, text, now, entities,
                                                 source=source, captured_at=captured_at,
                                                 history=history)
            if gathered is not None:
                return gathered

        # Questions about a known person / place / item or the user's own life
        # go to memory, never the agent. After the split, so a compound
        # message's parts (re-entering with split=False) each get this check.
        if not confirmed and reuse_uid is None and not store_first:
            recalled = self._memory_precheck(session, text, now, entities,
                                             source=source, captured_at=captured_at,
                                             history=history)
            if recalled is not None:
                return recalled

        if not confirmed and reuse_uid is None and not store_first and (
                _howto_question(text) or self._general_knowledge(text, bool(entities))
                or _general_question(text, bool(entities))):
            return self._explain_turn(session, text, history,
                                      source=source, captured_at=captured_at)

        _emit("Planning your request")
        plan = self._plan_one(session, text, now, history, confirmed=confirmed)
        kinds = ", ".join(dict.fromkeys(s.kind for s in plan.steps)) if plan.steps else "unknown"
        _emit("Plan ready", f"{len(plan.steps) or 1} step(s): {kinds}")
        steps = plan.steps or [Step(kind="unknown")]
        if not confirmed and not store_first and _is_question_turn(text) and any(
                s.kind == "store" for s in steps):
            # a question is never filed as a note ("I've been dizzy, what could cause
            # that?"); only an explicit save cue (handled by store_first) writes
            steps = [s for s in steps if s.kind != "store"] or [Step(kind="query", question=text)]
        if not confirmed and not _is_question_turn(text) and any(s.kind == "store" for s in steps):
            # a statement's clause is not a lookup ("I watched Past Lives, loved it")
            steps = [s for s in steps if not (s.kind == "query" and s.question
                                              and not _is_question_turn(s.question)
                                              and not _ASKS_FOR.match(s.question))]
        reuse_at = next((i for i, st in enumerate(steps) if st.kind == "store"), None)
        if reuse_uid is not None and reuse_at is None \
                and reuse_uid != _COMPOUND_UTT.get():
            # nothing will store it: the other paths record their own utterance
            # (a compound message's row is the whole message's: it stays)
            session.delete(session.get(m.Utterance, reuse_uid))
            session.flush()
        results = [
            self._dispatch_step(
                session, step,
                text=text, source=source, captured_at=captured_at, now=now,
                confirmed=confirmed, history=history,
                reuse_utterance_id=reuse_uid if i == reuse_at else None,
            )
            for i, step in enumerate(steps)
        ]
        return self._merge_results(results)

    # --- deterministic guards (route/guards.py): no model call -----------------
    def _context_turn(self, session, text, now, *, source, captured_at):
        """Waiting-for-a-context tasks: surface them when the context comes up
        ("heading to the pharmacy, anything to pick up?"), and offer to tick them
        off when the user is back. Deterministic: no model call."""
        from io_assistant.route import context as cx
        if cx.is_teaching(session, text):
            self._log_utterance(session, text=text, source=source, captured_at=captured_at,
                                resolved_intent="unknown", marker="context_alias")
            return HandleResult("unknown", None, cx.teach_alias(session, text, now),
                                intent_kind="answer")
        back = cx.back_from(session, text)
        if back is not None:
            ctx, rows = back
            q = (f"Want me to tick off {len(rows)} for {ctx['label'].lower()}: "
                 + ", ".join(r.title for r in rows) + "? Reply yes or no.")
            res = self._say(session, text, q, marker="context_back", source=source,
                            captured_at=captured_at)
            res.intent_kind = "gate"
            res.pending = PendingContextDone([r.id for r in rows], ctx["label"])
            return res
        got = cx.context_answer(session, text, now)
        if got is None:
            guess = cx.guess_question(session, text)
            if guess is None:
                return None
            res = self._say(session, text, guess[0], marker="context_guess", source=source,
                            captured_at=captured_at)
            res.intent_kind = "gate"
            res.pending = PendingAliasGuess(guess[1], guess[2], guess[3], guess[4])
            return res
        _emit("Checking what's waiting")
        return self._say(session, text, got[0], marker="context", source=source,
                         captured_at=captured_at)

    def _say(self, session, text, reply, *, source, captured_at, marker,
             ask: PendingQuestion | None = None, cards=None) -> HandleResult:
        self._log_utterance(session, text=text, source=source, captured_at=captured_at,
                            resolved_intent="unknown", marker=marker)
        return HandleResult("unknown", None, reply, intent_kind="answer", ask=ask,
                            cards=cards or [])

    def _history_person(self, session, history):
        """The one known person named in the most recent turn that names anyone
        (so "her" in "when's my appointment with her?" has a referent)."""
        if not history:
            return None
        from io_assistant.query.memory_route import find_known_entities
        for line in reversed(history.splitlines()[-8:]):
            people = {e.id: e for e in find_known_entities(session, line) if e.kind == "person"}
            if len(people) == 1:
                return next(iter(people.values()))
            if people:
                return None
        return None

    def _last_record(self, session, now):
        """The newest record the previous turn stored (the thing "that" means)."""
        last = session.execute(
            select(m.Utterance).order_by(m.Utterance.id.desc()).limit(1)).scalar_one_or_none()
        if last is None or abs((now - last.captured_at).total_seconds()) > 1800:
            return None
        return session.execute(
            select(m.Record).where(m.Record.source_utterance_id == last.id)
            .order_by(m.Record.id.desc()).limit(1)).scalar_one_or_none()

    def _guards(self, session, text, now, *, source, captured_at, history):
        from io_assistant.query.memory_route import find_known_entities
        from io_assistant.route import guards as g
        from io_assistant.route.reminder import is_reminder_request
        kw = dict(source=source, captured_at=captured_at)
        person = self._history_person(session, history)

        if history:
            from io_assistant.route.ellipsis import expand
            last = session.execute(
                select(m.Utterance).order_by(m.Utterance.id.desc()).limit(1)).scalar_one_or_none()
            if last is not None and abs((now - last.captured_at).total_seconds()) <= 1800:
                full = expand(text, last.text, [n for (n,) in session.execute(
                    select(m.Person.canonical_name)).all()])
                if full is not None:
                    _emit("Following on from your last message", full)
                    return self._handle_fresh(session, full, source=source, captured_at=captured_at,
                                              now=now, confirmed=False, history=history, split=False)

        c = g.clarify(text, has_history=bool(history), has_person=person is not None)
        if c is not None:
            _emit("Asking what you mean")
            # "Add a task" -> "What should I remind you about?" -> the answer fills it in
            fill = (PendingQuestion(handler="fill", original=text.strip().rstrip(".!?"), question=c.question)
                    if re.search(r"\b(?:task|reminder|to-?do|todo)\b", text, re.I)
                    and not re.search(r"\b(?:it|that|this|them|him|her)\b", text, re.I) else None)
            return self._say(session, text, c.question, marker="clarify", ask=fill, **kw)


        if g.retracted(text):
            return self._say(session, text, "Okay, I won't save anything.", marker="retracted", **kw)

        cant = g.cannot(text, reminder=is_reminder_request(text))
        if cant is not None:
            _emit("Can't do that")
            if cant.offer is None:
                return self._say(session, text, cant.reply, marker="cannot", **kw)
            q = f"{cant.reply} Want me to set a reminder instead?"
            return self._say(session, text, q, marker="cannot", ask=PendingQuestion(
                handler="offer_reminder", original=text, question=q, yes_no=True,
                args={"text": cant.offer}), **kw)

        habit = g.habit(text)
        if habit is not None:
            cadence, task = habit
            q = f"I can remind you {cadence} to {task}. Want me to set that up?"
            return self._say(session, text, q, marker="offer", ask=PendingQuestion(
                handler="offer_reminder", original=text, question=q, yes_no=True,
                args={"text": f"Remind me {cadence} to {task}"}), **kw)

        fixed = self._name_fix(session, text, now, **kw)
        if fixed is not None:
            return fixed

        edited = self._edit_last(session, text, now, **kw)
        if edited is not None:
            return edited

        mutated = self._mutate(session, text, now, history=history, **kw)
        if mutated is not None:
            return mutated

        if (person is not None and g.person_pronoun(text)
                and not any(e.kind == "person" for e in find_known_entities(session, text))):
            filled = g.fill_pronoun(text, person.name)
            if filled != text:
                _emit("Resolving who you mean", person.name)
                return self._handle_fresh(session, filled, source=source,
                                          captured_at=captured_at, now=now, confirmed=False,
                                          history=history, split=False)

        amb = g.ambiguous_first_name(text, [n for (n,) in session.execute(
            select(m.Person.canonical_name)).all()])
        if amb is not None:
            first, full = amb
            cands = [Candidate(str(i), n, {"name": n, "about": _about_person(session, n)})
                     for i, n in enumerate(full, 1)]
            q = f"Which {first} do you mean: " + " or ".join(full) + "?"
            return self._say(session, text, q, marker="clarify", ask=PendingQuestion(
                handler="pick_person", original=text, question=q, candidates=cands,
                args={"first": first}), **kw)
        return None

    def _fragment(self, session, text, now, *, history, source, captured_at):
        """Token-class fragments (route/guards.py fragment): one question, or a
        lookup of a bare noun; never a stored stub."""
        from io_assistant.route import guards as g
        from io_assistant.route.reminder import is_reminder_request
        kw = dict(source=source, captured_at=captured_at)
        frag = g.fragment(text, has_history=bool(history))
        if frag is not None and frag.startswith("ask:"):
            _emit("Asking what you mean")
            q = frag[4:]
            fill = (PendingQuestion(handler="fill", original=text.strip().rstrip(".!"), question=q)
                    if not re.search(r"\b(?:it|that|this|them|remind)\b", text, re.I) else None)
            return self._say(session, text, q, marker="clarify", ask=fill, **kw)
        if frag == "noun" and not is_reminder_request(text):
            # a bare "milk" / "dentist": look it up; never file it as a note
            answer = self._query.answer(session, text, now, context=history)
            if answer.n_rows:
                self._log_utterance(session, text=text, resolved_intent="query", **kw)
                return HandleResult("query", None, answer.text, cards=query_cards(session, answer),
                                    intent_kind="answer", shape=answer.shape)
            q = (f"What about “{text.strip().rstrip('.!')}”? I can add it to a list, set a reminder, "
                 "or note something about it.")
            return self._say(session, text, q, marker="clarify", **kw)
        return None

    def _edit_last(self, session, text, now, *, source, captured_at):
        """"make that Friday" / "actually 5pm" / "scratch that": change or remove
        the record the previous turn stored; never create a new one."""
        from io_assistant.extract.ack_template import day_label
        from io_assistant.resolve import dates
        from io_assistant.route import guards as g
        edit = g.parse_edit(text)
        if edit is None:
            return None
        rec = self._last_record(session, now)
        kw = dict(source=source, captured_at=captured_at, marker="edit")
        if edit.kind == "drop":
            if rec is None and re.fullmatch(r"\W*(?:ok(?:ay)?\W+)?never\s*mind\W*", text, re.I):
                return self._say(session, text, "Okay.", **kw)
            if rec is None and not re.search(r"\b(?:scratch|scrap|undo|last|previous)\b", text, re.I):
                return None          # "cancel it" may mean something else (a coding job)
            if rec is None:
                return self._say(session, text, "I don't have anything from this chat to "
                                 "undo. Which item do you mean?", **kw)
            title = rec.title
            session.delete(rec)
            session.flush()
            return self._mutated(session, text, f"Removed: {title}.", None, **kw)
        phrase = edit.phrase
        if rec is None or len(phrase.split()) > 5 or not (
                dates._DATEISH.search(phrase) or re.search(
                    r"\b(?:tomorrow|today|tonight|noon|midnight|morning|evening|afternoon|next|"
                    r"weekend)\b", dates._normalize(phrase))):
            return None
        res = dates.ground(phrase, now)
        if not res.ok or res.value is None:
            return None
        due = res.value
        occ = session.execute(
            select(m.Occasion).join(m.RecordOccasion, m.RecordOccasion.occasion_id == m.Occasion.id)
            .where(m.RecordOccasion.record_id == rec.id, m.Occasion.date.is_not(None))).scalars().first()
        bare_day = re.fullmatch(r"(?:the\s+)?\d{1,2}(?:st|nd|rd|th)?", phrase.strip(), re.I)
        if occ is not None and rec.due_at is None and rec.occurred_at is None:
            # "Dan's birthday is March 3rd" / "no wait, the 8th": the date lives on the occasion
            new = due.date()
            if bare_day:
                try:
                    new = occ.date.replace(day=due.day)
                except ValueError:
                    return None
            occ.date = new
            session.flush()
            return self._mutated(session, text, f"Updated: {occ.name}, now {new.strftime('%-d %B')}.", None, **kw)
        field = "occurred_at" if rec.due_at is None and rec.occurred_at is not None else "due_at"
        old = getattr(rec, field)
        if bare_day and old is not None:
            # "no wait, the 8th" after "the 3rd of March": same month
            try:
                due = old.astimezone(now.tzinfo).replace(day=due.day)
            except ValueError:
                return None
        has_day = re.search(r"\b(?:today|tonight|tomorrow|mon|tue|wed|thu|fri|sat|sun)", phrase, re.I)
        if res.precision == "time" and not has_day:
            base = (old or now).astimezone(now.tzinfo)       # "actually 5pm": keep the day
            due = base.replace(hour=due.hour, minute=due.minute, second=0, microsecond=0)
        setattr(rec, field, due)
        session.flush()
        when = day_label(due.astimezone(now.tzinfo).date(), now.date())
        if res.precision == "time":
            when += due.astimezone(now.tzinfo).strftime(" at %-I:%M%p").lower().replace(":00", "")
        return self._mutated(session, text, f"Updated: {rec.title}, now {when}.", rec, **kw)

    _RECORD_NOUN = re.compile(r"\b(?:task|reminder|note|entry|item|event|appointment|list|to-?do)s?\b", re.I)

    def _mutate(self, session, text, now, *, source, captured_at, history=None):
        """"Delete the car insurance task", "Move the plumber to Tuesday",
        "Take Dune off my reading list": change an existing record, never file
        the command as a new one (route/mutate.py). Clear match -> done now;
        close ones -> which one?; none -> says so (only when the message clearly
        names a stored item, else it falls through)."""
        from io_assistant.extract.ack_template import day_label
        from io_assistant.resolve import dates
        from io_assistant.route.mutate import match_records, parse_mutation, target_words
        from io_assistant.tasks.complete import set_record_status

        mu = parse_mutation(text)
        if mu is None:
            return None
        kw = dict(source=source, captured_at=captured_at, marker="edit")
        if mu.kind == "text":
            return self._say(session, text, "I can't edit an item's wording or rename lists yet. I can move "
                             "something to another date, remove it, or save a new note.", **kw)
        if mu.kind == "move":
            res = dates.ground(mu.when, now)
            if not res.ok or res.value is None:
                return None              # "set the table for dinner": not a reschedule
        if mu.recent:
            rec = self._last_record(session, now)
            rows = [rec] if rec is not None else []
            if not rows:
                return self._say(session, text, "I don't have anything from this chat to change. "
                                 "Which item do you mean?", **kw)
        else:
            live = session.execute(select(m.Record).where(
                or_(m.Record.status.is_(None), m.Record.status == "open"))
                .order_by(m.Record.id.desc()).limit(2000)).scalars().all()
            rows = match_records(live, mu.target, mu.list_name)
        what = " ".join(target_words(mu.target)) or mu.target
        if not rows:
            if mu.list_name or self._RECORD_NOUN.search(mu.target) or (
                    mu.kind == "drop" and re.match(r"^\W*(?:please\s+)?(?:delete|remove)\b", text, re.I)):
                return self._say(session, text, f"I couldn't find anything matching “{what}”, "
                                 "so nothing changed.", **kw)
            return None
        if len(rows) > 1:
            return self._say(session, text, "Which one do you mean?\n" + _numbered(rows)
                             + "\nSay it with a few more words and I'll change that one.", **kw)
        rec = rows[0]
        if mu.kind == "drop":
            if rec.status is not None:
                set_record_status(session, rec, "dropped", now)
                session.flush()
                return self._mutated(session, text, f"Removed: {rec.title}.", rec, **kw)
            title = rec.title
            session.delete(rec)
            session.flush()
            return self._mutated(session, text, f"Removed: {title}.", None, **kw)
        due = res.value
        field = "occurred_at" if rec.due_at is None and rec.occurred_at is not None else "due_at"
        old = getattr(rec, field)
        if res.precision == "time" and not re.search(
                r"\b(?:today|tonight|tomorrow|mon|tue|wed|thu|fri|sat|sun|\d{1,2}(?:st|nd|rd|th))", mu.when, re.I):
            base = (old or now).astimezone(now.tzinfo)        # "move it to 5pm": keep the day
            due = base.replace(hour=due.hour, minute=due.minute, second=0, microsecond=0)
        setattr(rec, field, due)
        session.flush()
        when = day_label(due.astimezone(now.tzinfo).date(), now.date())
        if res.precision == "time":
            when += due.astimezone(now.tzinfo).strftime(" at %-I:%M%p").lower().replace(":00", "")
        return self._mutated(session, text, f"Moved: {rec.title}, now {when}.", rec, **kw)

    def _mutated(self, session, text, message, rec, *, source, captured_at, marker):
        self._log_utterance(session, text=text, source=source, captured_at=captured_at,
                            resolved_intent="store", marker=marker)
        return HandleResult("store", None, message, intent_kind="ack",
                            cards=[_status_card(rec)] if rec is not None else [])

    def _plan_one(self, session, text, now, history, *, confirmed=False):
        return self._planner_for(text, confirmed)(
            text, now, context=self._decide_context(session, history))

    def _planner_for(self, text, confirmed=False):
        """Deterministic first: a plain possession/date fact skips the router
        (route/store_precheck.py) and goes straight to the store plan."""
        from io_assistant.route.reminder import is_reminder_request
        from io_assistant.route.store_precheck import is_store_statement
        if not confirmed and (is_store_statement(text) or is_reminder_request(text)):
            return self._planner.store_plan
        return self._planner.plan

    @staticmethod
    def _decide_context(session, history):
        from io_assistant.collections.registry import routing_preamble
        return routing_preamble(session) + (_for_call(history, "plan") or "") or None

    # --- compound messages ----------------------------------------------------
    def _split(self, text: str) -> list[str]:
        """The one model call for a compound-looking message. Any failure —
        backend error, bad JSON, empty, or parts that invent or drop words —
        falls back to the whole message as one part."""
        _emit("Splitting your message")
        try:
            parts = self._backend.split_message(text)
        except Exception:  # noqa: BLE001 — a failed split just means no split
            return [text]
        parts = [p.strip() for p in parts or [] if isinstance(p, str) and p.strip()]
        if len(parts) < 2 or not _split_is_faithful(text, parts):
            return [text]
        return parts

    def _handle_parts(self, session, text, parts, *, source, captured_at, now,
                      history) -> HandleResult:
        """Each part runs the per-utterance path on its own; DB writes happen
        here, in part order, in this one session. Parts are planned one after
        another: local Ollama serves one call at a time."""
        whole = m.Utterance(text=text, source=source, captured_at=captured_at,
                            resolved_intent="compound", marker="compound")
        session.add(whole)
        session.flush()
        _emit("Split into parts", f"{len(parts)} parts")
        token = _COMPOUND_UTT.set(whole.id)
        try:
            results = []
            for i, part in enumerate(parts):
                cancel.check()
                _emit(f"Part {i + 1} of {len(parts)}", part)
                results.append(self._handle_fresh(
                    session, part, source=source, captured_at=captured_at,
                    now=now, confirmed=False, history=history, split=False))
        finally:
            _COMPOUND_UTT.reset(token)
        return self._merge_parts(results)

    @staticmethod
    def _merge_parts(results: list[HandleResult]) -> HandleResult:
        """One reply from the parts, by template (no phrasing call): what was
        done, in part order, then the first question; further questions are
        queued and asked one per reply."""
        gates = [r for r in results if r.intent_kind == "gate" and r.pending is not None]
        done = [r for r in results if not any(r is g for g in gates)]
        cards: list = []
        for r in results:
            cards.extend(r.cards or [])
        stored = next((r.stored for r in results if r.stored is not None), None)
        msgs = [r.message for r in done]
        shape = "markdown" if any(r.shape != "text" for r in results) else "text"
        if not gates:
            kinds = {r.intent_kind for r in done}
            kind = ("answer" if "answer" in kinds else "ack" if "ack" in kinds
                    else done[0].intent_kind)
            primary = next((r.intent for r in done if r.intent == "query"), done[0].intent)
            return HandleResult(primary, stored, _join_messages(msgs), cards=cards,
                                intent_kind=kind, shape=shape)
        head = gates[0]
        pending = head.pending if len(gates) == 1 else PendingQueue(head.pending, gates[1:])
        msgs.append(head.message)
        if len(gates) > 1:
            msgs.append("I'll ask about the rest after that.")
        return HandleResult(head.intent, stored, _join_messages(msgs), cards=cards,
                            intent_kind="gate", pending=pending, shape=shape,
                            gate_kind=head.gate_kind)

    @staticmethod
    def _next_queued(res: HandleResult, queued: list) -> HandleResult:
        """After the head of a PendingQueue is answered: keep the queue under a
        re-asked head, or move on to the next queued question."""
        if res.pending is not None:
            res.pending = PendingQueue(res.pending, queued)
            return res
        if not queued:
            return res
        nxt, rest = queued[0], queued[1:]
        res.message = _join_messages([res.message, nxt.message])
        res.pending = nxt.pending if not rest else PendingQueue(nxt.pending, rest)
        res.intent_kind = "gate"
        res.gate_kind = nxt.gate_kind
        return res

    def _log_utterance(self, session, *, text, source, captured_at,
                       resolved_intent, marker=None) -> m.Utterance:
        """The verbatim utterance row for this turn. In a compound turn that is
        the full message's row (one per message), not a row per part."""
        uid = _COMPOUND_UTT.get()
        if uid is not None:
            u = session.get(m.Utterance, uid)
            if u is not None:
                return u
        u = m.Utterance(text=text, source=source, captured_at=captured_at,
                        resolved_intent=resolved_intent, marker=marker)
        session.add(u)
        session.flush()
        return u

    def _dispatch_step(
        self, session, step: Step, *, text, source, captured_at, now, confirmed, history,
        reuse_utterance_id: int | None = None,
    ) -> HandleResult:
        cancel.check()
        if step.kind == "file" and self._config.agent.enabled:
            from io_assistant.route.file_intent import is_file_intent, stays_in_file_path
            if not (is_file_intent(text) or stays_in_file_path(text, _for_call(history, "agent"))):
                step = Step(kind="unknown")    # the router over-called "file": memory first
        if step.kind == "unknown" and self._config.agent.enabled:
            from io_assistant.route.file_intent import is_file_intent, stays_in_file_path
            if is_file_intent(text) or stays_in_file_path(text, _for_call(history, "agent")):
                return self._agent_turn(text, history)
            # not about files: a memory answer first (the agent only knows
            # files); it gets the turn only when memory has nothing to say
            _emit("Searching your memory", text)
            answer = self._query.answer(session, text, now, context=history)
            if (answer.n_rows or _MEMORY_QUESTION.search(text)
                    or (history and len(text.split()) <= 4)):   # a short follow-up stays here
                self._log_utterance(session, text=text, source=source,
                                    captured_at=captured_at, resolved_intent="query")
                return HandleResult("query", None, answer.text,
                                    cards=query_cards(session, answer),
                                    intent_kind="answer", shape=answer.shape)
            return self._agent_turn(text, history)
        if step.kind == "unknown":
            return HandleResult(
                "unknown", None,
                "I didn't catch that - please rephrase and try again.",
                intent_kind="unknown",
            )

        if step.kind == "query":
            _emit("Searching your memory", step.question or text)
            answer = self._query.answer(session, step.question or text, now, context=history)
            if not answer.n_rows and not confirmed and self._ask_the_model(session, text):
                # nothing in memory and not about the user's own things: the general answer
                return self._explain_turn(session, text, history, source=source, captured_at=captured_at)
            self._log_utterance(session, text=text, source=source, captured_at=captured_at,
                                    resolved_intent="query")
            _emit("Answer ready", f"{answer.n_rows} record(s) used")
            offer = None if (answer.n_rows or confirmed) else _statement_offer(text)
            if offer is not None:
                q = f"{answer.text} Want me to save it?"
                return HandleResult("query", None, q, intent_kind="answer", ask=PendingQuestion(
                    handler="offer_reminder", original=text, question=q, yes_no=True,
                    args={"text": offer}))
            return HandleResult(
                "query", None, answer.text,
                cards=query_cards(session, answer),
                intent_kind="answer", shape=answer.shape,
            )

        if step.kind == "file":
            self._log_utterance(session, text=text, source=source, captured_at=captured_at,
                                    resolved_intent="file")
            if not self._config.files.enabled:
                return HandleResult(
                    "file", None,
                    "I can't open files yet — enable [files] in config.toml first.",
                    intent_kind="unknown",
                )
            _emit("Reading your files", step.question or text)
            res = self._file_turn(session, step.question or text, now, history)
            if res.miss and self._config.agent.enabled:
                return self._agent_turn(text, history)   # beyond the index: the agent
            return res

        if step.kind == "action":
            _emit("Running", step.action or "")
            return self._run_action(session, step, text=text, source=source,
                                    captured_at=captured_at, now=now, history=history)

        # step.kind == "store"
        extraction = step.extraction
        from io_assistant.route.reminder import is_reminder_request, shape_reminder
        if is_reminder_request(text):       # a reminder is always a write
            extraction = shape_reminder(session, extraction, text)
        if extraction is None:
            if reuse_utterance_id is not None:
                utt = session.get(m.Utterance, reuse_utterance_id)
                if utt.marker != "compound":    # a compound row keeps its marker
                    utt.marker = "extraction_failed"
                session.flush()
            else:
                self._log_utterance(session, text=text, source=source,
                                    captured_at=captured_at, resolved_intent="store",
                                    marker="extraction_failed")
            return HandleResult(
                "store", None, "I couldn't make sense of that to store it.",
                intent_kind="error",
            )
        # deterministic check: only a to-do cue in the user's words makes an
        # open task (extract/validate.py); the model is not asked
        from io_assistant.collections.registry import collection_kinds
        from io_assistant.extract.validate import enforce_task_cues
        extraction = enforce_task_cues(extraction, text,
                                       list_kinds=collection_kinds(session))
        if not confirmed and reuse_utterance_id is None:   # None: close_record already missed
            spec = self._speculative_complete(session, text, now,
                                              source=source, captured_at=captured_at,
                                              extraction=extraction)
            if spec is not None:
                return spec
        n_rec = len(getattr(extraction, "records", []) or [])
        _emit("Saving to memory",
              f"{n_rec} record(s), "
              f"{len(getattr(extraction, 'people', []) or [])} people")
        return self._store(
            session, text=text, source=source, captured_at=captured_at, now=now,
            extraction=extraction, confirmed=confirmed, history=history,
            existing_utterance_id=reuse_utterance_id,
        )

    @staticmethod
    def _merge_results(results: list[HandleResult]) -> HandleResult:
        """One step → return it. Several steps → one combined turn. A gate on
        any step pauses the whole turn (remaining steps are dropped for now)."""
        results = [r for r in results if r is not None]
        if not results:
            return HandleResult("unknown", None, "I didn't catch that.",
                                intent_kind="unknown")
        if len(results) == 1:
            return results[0]

        for r in results:
            if r.intent_kind == "gate":
                return r

        parts = [r.message.strip() for r in results if r.message and r.message.strip()]
        cards: list = []
        for r in results:
            cards.extend(r.cards or [])
        kinds = {r.intent_kind for r in results}
        intent_kind = "answer" if "answer" in kinds else ("ack" if "ack" in kinds else "unknown")
        stored = next((r.stored for r in results if r.stored is not None), None)
        primary = next((r.intent for r in results if r.intent == "query"), results[0].intent)
        shape = "markdown" if any(r.shape != "text" for r in results) or len(parts) > 1 else "text"
        return HandleResult(
            primary, stored, "\n\n".join(parts) or results[0].message,
            cards=cards, intent_kind=intent_kind, shape=shape,
        )

    def _run_action(self, session, step: Step, *, text, source, captured_at, now, history):
        """Dispatch a capability step. Phase 4 wires real handlers; for now an
        unknown or unhandled action degrades to a query so nothing breaks."""
        from io_assistant.actions.registry import validate_action

        checked = validate_action(step.action or "", step.args or {})
        handlers = self._action_handlers()
        if checked is None or checked[0] not in handlers:
            return self._dispatch_step(
                session, Step(kind="query", question=text),
                text=text, source=source, captured_at=captured_at, now=now,
                confirmed=False, history=history,
            )
        slug, args = checked
        return handlers[slug](
            session, args, text=text, source=source, captured_at=captured_at,
            now=now, history=history,
        )

    def _action_handlers(self):
        h = {
            "complete_record": self._action_complete_record,
            "open_folder": self._action_open_folder,
            "show_photos": self._action_show_photos,
            "search_files": self._action_search_files,
            "theme_planet": self._action_theme_planet,
        }
        if self._config.web.enabled:
            h["web"] = self._action_web
            h["track"] = self._action_track
        return h

    def _action_track(self, session, args, *, text, **_):
        from io_assistant.web.trackers import match_catalogue
        spec = match_catalogue(args.get("label") or text)
        if spec is None:
            return HandleResult(
                "query", None,
                "I don't have a way to track that yet — I can track exchange "
                "rates and gold/crypto prices.",
                intent_kind="unknown",
            )
        from io_assistant.web.poller import poll_tracker, register_tracker
        from io_assistant.web.search import WebSearcher

        tracker = register_tracker(session, spec)
        ok = poll_tracker(session, WebSearcher(self._config.web), tracker,
                          local_now())
        session.flush()
        if ok and tracker.last_value:
            return HandleResult(
                "query", None,
                f"Tracking {spec.label} — it's {tracker.last_value}"
                f"{(' ' + tracker.last_unit) if tracker.last_unit else ''} right now. "
                f"I'll check every {spec.interval_min // 60 or 1}h so you can ask "
                f"how it's changed.",
                intent_kind="ack",
            )
        return HandleResult(
            "query", None,
            f"Tracking {spec.label} from now on. I couldn't read a value on the "
            f"first check — I'll keep trying.",
            intent_kind="ack",
        )

    def _action_web(self, session, args, *, text, source, captured_at, now, history, **_):
        raw_kind = str(args.get("kind") or "").lower()
        kind = "news" if raw_kind == "news" else "fact"
        res = self._run_web(session, args.get("query") or text, kind, now,
                            source=source, captured_at=captured_at)
        if res is not None:
            return res
        return HandleResult(
            "query", None,
            "I couldn't find anything current on that.",
            intent_kind="unknown",
        )

    def _action_open_folder(self, session, args, *, text, now, history, **_):
        from io_assistant.files.command import FileCommand
        return self._file_open(session, FileCommand(action="open", phrase=args.get("name") or text, path=None, original=text))

    def _action_search_files(self, session, args, *, text, now, history, **_):
        from io_assistant.files.cards import files_card
        answer = self._files.search(session, args.get("query") or text, now,
                                    gate=self._gate, context=history)
        return HandleResult("file", None, answer.text, cards=[files_card(answer)],
                            intent_kind="files", shape=answer.shape)

    def _open_precheck(self, session, text, *, source, captured_at):
        """"Open / pull up / show my work folder": the verb table is
        files/aliases.py OPEN_ALIASES; resolves with files/folders.py and
        opens it in the file explorer. No model call at all."""
        from io_assistant.conversation.pending import _norm as _norm_answer, points_at_it
        from io_assistant.files.command import open_precheck

        cmd = open_precheck(text)
        if cmd is None and self._config.files.enabled and points_at_it(_norm_answer(text)) \
                and _OPEN_IT.search(text):
            # "pull it up" with nothing named (no folder in play): ask, never recall
            return HandleResult("file", None, "Which folder should I open? Tell me its name.",
                                intent_kind="unknown")
        if cmd is None or not self._config.files.enabled:
            return None
        res = self._file_open(session, cmd)
        if res.miss and cmd.path:     # a path IO can't see: the agent may still reach it
            return None
        _emit("Opening", cmd.phrase or cmd.path or "")
        self._log_utterance(session, text=text, source=source, captured_at=captured_at,
                            resolved_intent="file")
        return res

    def _register_precheck(self, session, text, *, source, captured_at):
        """"Organise/index/catalogue my Documents folder (and rename it all)":
        a register verb (files/aliases.py) with a folder word or a path is a
        folder command whatever the router would say — no model, no split."""
        from io_assistant.files.command import classify_file_command

        cmd = classify_file_command(text)
        if cmd.action != "register":
            return None
        folder_word = re.search(r"\b(?:folders?|directory|directories)\b", text, re.I)
        # a bare "/x" in "remember to ask mum/dad" is not a path
        if not folder_word and not (cmd.path and cmd.verb in
                                    {"index", "register", "organise", "organize",
                                     "catalogue", "catalog", "scan"}):
            return None
        _emit("Indexing", cmd.phrase or cmd.path or "")
        self._log_utterance(session, text=text, source=source, captured_at=captured_at,
                            resolved_intent="file")
        return self._file_register(session, cmd)

    def _faces_precheck(self, session, text: str):
        """"photos of Areeba" / "how many photos of Dan" / "last photo of
        Maya": answered from the face library when the name is a person IO has
        named in a face group, in the opted-in folders. Regex + SQL, no model.
        Anything else (including unnamed people) falls through unchanged."""
        from io_assistant.faces import query as fq

        q = fq.parse(text)
        if q is None:
            return None
        ans = fq.answer(session, q)
        if ans is None:
            return None
        if not ans.nodes:
            return HandleResult("file", None, ans.text, intent_kind="answer")
        from io_assistant.files.cards import gallery_card
        from io_assistant.files.gallery import gallery_from_nodes

        card = gallery_from_nodes(session, ans.nodes, label=f"photos of {ans.label}")
        return HandleResult("file", None, ans.text, cards=[gallery_card(card)],
                            intent_kind="gallery", shape="text")

    def _action_show_photos(self, session, args, *, text, now, history, **_):
        from io_assistant.files.cards import gallery_card
        from io_assistant.files.gallery import gallery_from_nodes
        from io_assistant.files.media_query import media_nodes_for_terms, terms_from_question

        raw = args.get("of")
        if isinstance(raw, str):
            raw = [raw]
        terms = list(raw or []) or terms_from_question(text, self._config.owner_name)

        if terms:       # a named person in the face library answers first (deterministic)
            from io_assistant.faces import query as fq
            seen = fq.answer(session, fq.FaceQuery("show", [t for t in terms if t])) if all(terms) else None
            if seen is not None and seen.nodes:
                card = gallery_from_nodes(session, seen.nodes, label=f"photos of {seen.label}")
                return HandleResult("file", None, seen.text, cards=[gallery_card(card)],
                                    intent_kind="gallery", shape="text")

        nodes, matched_all = media_nodes_for_terms(
            session, terms, owner_name=self._config.owner_name)
        if not nodes:
            who = ", ".join(t for t in terms if t) or "that"
            return HandleResult("file", None,
                                f"I don't have any photos or videos tagged with {who} yet.",
                                intent_kind="unknown")
        label = ("photos of " + ", ".join(terms)) if terms else "recent photos"
        card = gallery_from_nodes(session, nodes, label=label)
        pre = "" if matched_all or not terms else "Closest matches — "
        return HandleResult(
            "file", None,
            f"{pre}{card.count} item{'' if card.count == 1 else 's'}"
            + (f" of {', '.join(terms)}" if terms else ""),
            cards=[gallery_card(card)], intent_kind="gallery", shape="text")

    # --- galaxy map restyle (see io_assistant/galaxy/chat.py) ---------------
    def _galaxy_precheck(self, session, text: str):
        """A restyle request ("make the family planet warmer") → handled here,
        before planning; anything else → None. No model call to decide."""
        from io_assistant.galaxy.build import planet_index
        from io_assistant.galaxy.chat import theme_precheck

        planets = planet_index(session)
        if not theme_precheck(text, planets):
            return None
        return self._restyle_planet(text, text, planets)

    def _action_theme_planet(self, session, args, *, text, **_):
        from io_assistant.galaxy.build import planet_index
        named = " ".join(str(args.get(k) or "") for k in ("planet", "request")).strip()
        return self._restyle_planet(named or text, text, planet_index(session))

    def _restyle_planet(self, target_text: str, text: str, planets: list[dict]):
        """Python picks the planet and parses the request; the model is asked
        for a *proposal* only when the parser finds nothing. Replies are
        templates."""
        from io_assistant.galaxy import chat
        from io_assistant.galaxy.themes import PRESETS, apply_patch, clamp_patch
        from io_assistant.models_domain import GalaxyThemeCard

        planet = chat.match_planet(target_text, planets) or chat.match_planet(text, planets)
        if planet is None:
            names = ", ".join(p["label"] for p in planets)
            return HandleResult(
                "query", None,
                f"Which planet should I restyle? Your galaxy has: {names}.",
                intent_kind="unknown",
            )
        store, pid, label = self._galaxy_themes, planet["id"], planet["label"]
        current = store.resolved(pid)
        if chat.wants_reset(text):
            store.reset(pid)
            return HandleResult(
                "query", None, f"Done — the {label} planet is back to its original look.",
                cards=[GalaxyThemeCard(planet=pid, label=label, theme=store.resolved(pid))],
                intent_kind="ack",
            )
        _emit("Restyling", f"the {label} planet")
        # Deterministic first: the parser's table of colour, look and adjective
        # words handles almost every request with no model call. Only when it
        # finds nothing does the model get one small structured call, and
        # Python clamps whatever comes back.
        patch = chat.keyword_patch(text, current)
        if not patch:
            propose = getattr(self._backend, "propose_theme", None)
            if propose is not None:
                try:
                    proposal = clamp_patch(propose(text, label, current, list(PRESETS)))
                except Exception:       # a bad or missing proposal changes nothing
                    proposal = {}
                patch = chat.merge_patches(proposal, {}, text)
        new = apply_patch(current, patch) if patch else current
        if new == current:
            return HandleResult(
                "query", None,
                f"I couldn't tell what to change on the {label} planet. I can set a "
                f"colour, a look ({', '.join(PRESETS)}), rings, glow or atmosphere.",
                intent_kind="unknown",
            )
        store.put(pid, new)
        return HandleResult(
            "query", None,
            f"Done — the {label} planet is now {chat.describe(text, current, new)}.",
            cards=[GalaxyThemeCard(planet=pid, label=label, theme=new)],
            intent_kind="ack",
        )

    # --- task completion (see io_assistant/tasks/complete.py) ----------------
    def _complete_precheck(self, text: str) -> str | None:
        """'done' | 'dropped' | None — deterministic, no model. Only says that
        this turn changes an existing task's status; never which one."""
        t = (text or "").strip()
        if not t or len(t.split()) > _COMPLETE_MAX_WORDS:
            return None
        if _COMPLETE_QUESTION.search(t):
            return None
        if _COMPLETE_DONE.search(t):
            return "done"
        if _COMPLETE_DROP.search(t):
            return "dropped"
        return None

    def _checkable_kinds(self, session) -> set[str]:
        from io_assistant.collections.registry import checkable_kinds
        return {"task", "chore"} | checkable_kinds(session)

    def _try_complete(self, session, text, now, *, source, captured_at,
                      phrase: str | None = None, fallthrough: bool = False):
        """Close the open task `text` (or `phrase`, when the decide model named
        it) refers to. Matched or ambiguous -> a HandleResult (falling through
        would file a duplicate of the task being closed). No open match ->
        with `fallthrough` (the regex pre-check path), a _NoOpenMatch carrying
        the flushed utterance so the caller stores it as news ("I finished the
        marathon"); otherwise an ack."""
        from io_assistant.tasks.complete import close_record, set_record_status

        target = self._complete_precheck(text) or "done"
        match_on = (phrase.strip() if isinstance(phrase, str) else "") \
            or _completion_phrase(text)
        utt = self._log_utterance(session, text=text, source=source,
                                  captured_at=captured_at, resolved_intent="store",
                                  marker="complete")
        out = close_record(session, match_on, now,
                           checkable_kinds=self._checkable_kinds(session),
                           target_status=target)
        if out.status == "matched":
            set_record_status(session, out.record, target, now)
            session.flush()
            return HandleResult("store", None, _closed_message(target, out.record),
                                intent_kind="ack", cards=[_status_card(out.record)])
        if out.status == "ambiguous":
            # id order, not score order, so the numbering is stable and reads
            # oldest-first — "the first one" means the first one listed.
            rows = sorted(out.candidates, key=lambda r: r.id)
            return HandleResult(
                "store", None,
                f"Which one do you mean?\n{_numbered(rows)}",
                intent_kind="gate",
                pending=PendingComplete(candidate_ids=[r.id for r in rows],
                                        target_status=target),
            )
        if fallthrough:
            if utt.marker == "complete":     # a compound row keeps "compound"
                utt.marker = None
                session.flush()
            return _NoOpenMatch(utt.id)
        return HandleResult("store", None, "I don't see an open task like that.",
                            intent_kind="ack")

    def _speculative_complete(self, session, text, now, *, source,
                              captured_at, extraction) -> HandleResult | None:
        """Second-chance completion check for phrasing `_complete_precheck`
        misses (e.g. the task's own verb restated in past tense: "I called
        the dentist"). Runs only for a turn the regex precheck already let
        through to `store`, and never closes anything itself: on a match it
        asks "Did you finish X?" (`PendingConfirmDone`). Skipped outright for
        new/future work (`_speculative_guard`) and for a message that opens
        with the matched task's own verb unchanged. Returns None so the
        caller stores normally."""
        from io_assistant.tasks.complete import close_record

        if _speculative_guard(text) or not _SPEC_PAST.search(text or ""):
            return None
        out = close_record(session, text, now,
                           checkable_kinds=self._checkable_kinds(session),
                           target_status="done")
        if out.status == "matched":
            rows = [out.record]
        elif out.status == "ambiguous":
            rows = sorted(out.candidates, key=lambda r: r.id)
        else:
            return None
        if _restates_task_verb(text, rows):
            return None
        # Keep the verbatim utterance now, so an unanswered question never
        # loses what the user said; "no" files the note against this row.
        utt = self._log_utterance(session, text=text, source=source,
                                  captured_at=captured_at, resolved_intent="store",
                                  marker="confirm_done")
        pending = PendingConfirmDone(
            candidate_ids=[r.id for r in rows], utterance_id=utt.id,
            extraction=extraction, utterance_text=text, source=source,
            captured_at=captured_at,
        )
        if len(rows) == 1:
            message = (f"Did you finish \u201c{rows[0].title}\u201d? Say yes to "
                       f"mark it done, or no and I'll save what you said as is.")
        else:
            message = (f"Did you finish one of these?\n{_numbered(rows)}\n"
                       f"Pick one, or say no and I'll save what you said as is.")
        return HandleResult("store", None, message, intent_kind="gate",
                            pending=pending, gate_kind="confirm_done")

    def _resolve_confirm_done(self, session, pending: PendingConfirmDone,
                              reply_text: str, *, history=None) -> HandleResult:
        """Yes (or a pick) closes the task; anything else stores the original
        utterance as if the speculative check had never fired. Pure Python."""
        from io_assistant.tasks.complete import set_record_status

        rows = [r for r in (session.get(m.Record, i) for i in pending.candidate_ids)
                if r is not None and r.status == "open"]
        reply = (reply_text or "").strip()
        pick = None
        if rows and not _CONFIRM_NO.search(reply):
            if len(rows) == 1:
                pick = rows[0] if _CONFIRM_YES.search(reply) else None
            else:
                pick = _pick_candidate(reply, rows)
                if pick is None and _CONFIRM_YES.search(reply):
                    return HandleResult(
                        "store", None,
                        f"Which one did you finish?\n{_numbered(rows)}\n"
                        f"Or say no and I'll save what you said as is.",
                        intent_kind="gate", pending=pending,
                        gate_kind="confirm_done")
        utt = session.get(m.Utterance, pending.utterance_id)
        # a compound message's row keeps its own "compound" marker
        own_row = utt is not None and utt.marker == "confirm_done"
        if pick is not None:
            set_record_status(session, pick, "done", session_now(session))
            if own_row:
                utt.marker = "complete"
            session.flush()
            return HandleResult("store", None, _closed_message("done", pick),
                                intent_kind="ack", cards=[_status_card(pick)])
        if own_row:
            utt.marker = None
            session.flush()
        return self._store(
            session, text=pending.utterance_text, source=pending.source,
            captured_at=pending.captured_at, now=pending.captured_at,
            extraction=pending.extraction, confirmed=False,
            existing_utterance_id=utt.id if utt is not None else None,
            history=history,
        )

    @staticmethod
    def _leaves_gate(session, pending, text: str) -> bool:
        """A completion gate answered with a question that isn't yes/no/a pick."""
        if not _is_question_turn(text) or _CONFIRM_YES.search(text) or _CONFIRM_NO.search(text):
            return False
        rows = [r for r in (session.get(m.Record, i) for i in pending.candidate_ids) if r is not None]
        return _pick_candidate(text, rows) is None if rows else True

    def _resolve_completion(self, session, pending: PendingComplete,
                            reply_text: str) -> HandleResult:
        from io_assistant.tasks.complete import set_record_status

        rows = [r for r in (session.get(m.Record, i) for i in pending.candidate_ids)
                if r is not None and r.status == "open"]
        if not rows:
            return HandleResult("store", None, "I don't see an open task like that.",
                                intent_kind="ack")
        if len(rows) != len(pending.candidate_ids):
            # Something closed since the gate went out, so the numbering the
            # user is answering is stale — re-ask against what's still open
            # rather than letting "the first one" land on the wrong row.
            return HandleResult(
                "store", None,
                f"Some of those are already closed — which one do you mean?"
                f"\n{_numbered(rows)}",
                intent_kind="gate",
                pending=PendingComplete(candidate_ids=[r.id for r in rows],
                                        target_status=pending.target_status),
            )
        pick = _pick_candidate(reply_text, rows)
        if pick is None:
            return HandleResult("store", None,
                                f"Still not sure — which one?\n{_numbered(rows)}",
                                intent_kind="gate", pending=pending)
        set_record_status(session, pick, pending.target_status, session_now(session))
        session.flush()
        return HandleResult("store", None,
                            _closed_message(pending.target_status, pick),
                            intent_kind="ack", cards=[_status_card(pick)])

    def _action_complete_record(self, session, args, *, text, source, captured_at,
                                now, history=None, **_):
        if _speculative_guard(text):
            # add / remind / future wording is new work, whatever the model
            # picked: never a close. Store it, through the same store branch
            # (and guarded speculative check) as any other store turn.
            try:
                extraction = self._backend.extract(text, now, context=_for_call(history, "extract"))
            except Exception:  # noqa: BLE001 — store branch reports the failure
                extraction = None
            return self._dispatch_step(
                session, Step(kind="store", extraction=extraction),
                text=text, source=source, captured_at=captured_at, now=now,
                confirmed=False, history=history)
        # No `what` (or an empty one) -> _try_complete derives the phrase from
        # the utterance itself, same as the pre-check path.
        return self._try_complete(session, text, now, source=source,
                                  captured_at=captured_at,
                                  phrase=args.get("what"))

    # --- web-backed answers (Tiers A & C; see io_assistant/web/) -------------
    def _web_precheck(self, text: str, *, known_entity: bool = False) -> str | None:
        """'news' | 'fact' | None — a deterministic first pass so the common
        shapes never cost a planner call. ``known_entity``: the text names a
        person / place / item in memory, so a general-knowledge shape
        ("how old is Maya?") is not a web question."""
        if not self._config.web.enabled or not text:
            return None
        t = text.strip()
        if _WEB_TRACK.search(t):
            from io_assistant.web.trackers import match_catalogue
            if match_catalogue(t) is not None:
                return "track"
        if _WEB_PERSONAL.search(t):
            return None
        if _WEB_NEWS.search(t):
            return "news"
        if _WEB_FACT.search(t):
            return "fact"
        if not known_entity and _WEB_GK.search(t) and not _WEB_FILEISH.search(t):
            return "fact"
        return None

    @staticmethod
    def _general_knowledge(text: str, known_entity: bool) -> bool:
        """A timeless fact question ("capital of Australia", "ounces in a pound"):
        answered from the model's general knowledge (the `explain` call), never
        from memory rows ("I don't have anything on that"). Live data (prices,
        weather, news, "today") is left alone: that needs the web or an honest
        "can't check"."""
        t = (text or "").strip()
        return bool(
            _WEB_GK.search(t) and not known_entity
            and not (_WEB_PERSONAL.search(t) or _WEB_FILEISH.search(t) or _WEB_NEWS.search(t)
                     or _WEB_LIVE.search(t)))

    @property
    def _web_answerer(self):
        wa = getattr(self, "_web_answerer_cached", None)
        if wa is None:
            from io_assistant.web.answer import WebAnswerer
            wa = WebAnswerer(self._config, self._backend)
            self._web_answerer_cached = wa
        return wa

    def _run_web(self, session, question: str, kind: str, now, *,
                 source: str, captured_at: datetime) -> HandleResult | None:
        """Run the web path. Returns None (not a HandleResult) when it can't
        help, so the caller falls back to normal planning. Order: Tier B
        (own `reading` records) → Tier A/C (`WebAnswerer`)."""
        from io_assistant.models_domain import WebCard, WebSource

        _emit("Looking it up on the web", f"{kind}: {question}")
        tb = self._tracker_answer(session, question, now)
        if tb is not None:
            _emit("Answered from a tracked figure")
            self._log_utterance(session, text=question, source=source,
                                    captured_at=captured_at,
                                    resolved_intent="query", marker="web")
            return HandleResult(
                "query", None, tb, cards=[WebCard(tier="b", kind="fact")],
                intent_kind="answer", shape="text",
            )

        from io_assistant.web.answer import WEB_DOWN, WebUnavailable

        try:
            ans = self._web_answerer.answer(session, question, kind=kind, now=now)
        except WebUnavailable:
            # SearXNG is down: say so (a template). Falling through would send
            # the turn to the planner and then the agent, which can't search.
            _emit("Web search is unavailable")
            session.add(m.Utterance(text=question, source=source, captured_at=captured_at,
                                    resolved_intent="query", marker="web_down"))
            session.flush()
            return HandleResult("query", None, WEB_DOWN, intent_kind="unknown",
                                shape="text")
        except Exception:  # noqa: BLE001 — never let a web hiccup break the turn
            return None
        if ans is None:
            return None

        self._log_utterance(session, text=question, source=source, captured_at=captured_at,
                                resolved_intent="query", marker="web")
        card = WebCard(
            tier=ans.tier, kind=ans.kind, cached=ans.cached,
            sources=[WebSource(title=s.get("title") or s.get("url") or "source",
                               url=s.get("url") or "")
                     for s in ans.sources if s.get("url")],
        )
        return HandleResult(
            "query", None, ans.text, cards=[card],
            intent_kind="answer", shape="text",
        )

    def _tracker_answer(self, session, question: str, now: datetime) -> str | None:
        """Answer from `reading` records if a tracker covers this figure.
        Registers + polls the tracker once if it's known but not yet running,
        so the first 'what's X' still gets a live number."""
        from io_assistant.web.trackers import match_catalogue

        spec = match_catalogue(question)
        if spec is None:
            return None
        from io_assistant.web.poller import (
            delta_reading, latest_readings, poll_tracker, register_tracker,
        )

        readings = latest_readings(session, spec.label)
        if not readings:
            try:
                from io_assistant.web.search import WebSearcher
                tracker = register_tracker(session, spec)
                poll_tracker(session, WebSearcher(self._config.web), tracker, now)
                session.flush()
            except Exception:  # noqa: BLE001
                return None
            readings = latest_readings(session, spec.label)
        d = delta_reading(readings, now)
        if d is None or d.get("current_raw") is None:
            return None
        return _phrase_reading(d, want_delta=bool(_WEB_DELTA.search(question)))

    def _store(
        self,
        session,
        *,
        text: str,
        source: str,
        captured_at: datetime,
        now: datetime,
        extraction: ExtractionResult,
        confirmed: bool,
        existing_utterance_id: int | None = None,
        history: str | None = None,
    ) -> HandleResult:
        from io_assistant.route.guards import is_stub_title
        stubs = [r for r in extraction.records if is_stub_title(r.title or "")]
        if stubs and not confirmed:
            # "remind me" / "call" / "Noted" are not things to keep (a split artefact
            # or an empty request): drop them; nothing left -> one question
            extraction.records = [r for r in extraction.records if r not in stubs]
            if not (extraction.records or extraction.people or extraction.places
                    or extraction.items or extraction.occasions):
                return self._say(session, text, "What should I remind you about, or note down?",
                                 marker="clarify", source=source, captured_at=captured_at)
        resolver = EntityResolver(session, self._embedder, self._config.resolver)
        try:
            if existing_utterance_id is None:
                # a compound message's parts all file against its one row
                existing_utterance_id = _COMPOUND_UTT.get()
            result = persist_store(
                session,
                self._embedder,
                resolver,
                utterance_text=text,
                source=source,
                captured_at=captured_at,
                extraction=extraction,
                now=now,
                confidence_gate=self._config.resolver.confidence_gate_threshold,
                confirmed=confirmed,
                existing_utterance_id=existing_utterance_id,
            )
        except PersistError as e:
            # The write pass rolled back to its SAVEPOINT; the utterance row
            # flushed before it is still live in this session and the caller
            # commits after we return. Never re-raise — that would take the
            # verbatim utterance down with the failed write.
            return HandleResult(
                "store",
                None,
                "Something went wrong while storing that — I've kept a note "
                f"of what you said, but couldn't file it. ({e})",
                intent_kind="error",
            )

        if result.gated:
            suffix = (
                " Reply 'yes' to use it, or rephrase."
                if any(r.startswith("ambiguous ") for r in result.gate_reasons)
                else " Reply 'yes' to confirm."
            )
            joined = "; ".join(result.gate_reasons)
            if not joined.endswith(("?", ".", "!")):
                joined += "."
            message = "Before I store this: " + joined + suffix
            return HandleResult(
                "store",
                result,
                message,
                intent_kind="gate",
                pending=PendingStore(
                    utterance_id=result.utterance_id,
                    extraction=extraction,
                    text=text,
                    source=source,
                    captured_at=captured_at,
                ),
            )

        # deterministic first: the ack is a template over the persisted rows
        message = ack_text(session, result, extraction, now)
        if result.undated:
            said = " or ".join(f"“{p}”" for p in result.undated[:2])
            message += f" I couldn't pin down a date from {said}, so it's saved without one."
        return HandleResult(
            "store", result, message,
            cards=store_cards(session, result), intent_kind="ack",
        )

    def _file_turn(self, session, text: str, now, history) -> HandleResult:
        from io_assistant.files.cards import files_card
        from io_assistant.files.command import classify_file_command

        cmd = classify_file_command(text)
        if cmd.action == "register":
            return self._file_register(session, cmd)
        if cmd.action == "open":
            return self._file_open(session, cmd)
        # media / possession lookup ("pictures of me and Nafay", "pull up my
        # passport", "where's my CNIC card") -> a gallery via file_tags
        if re.search(
            r"\b(photos?|pictures?|pics?|videos?|clips?|scans?)\b"
            r"|\b(pull up|show me|bring up|find|get me|where('?s| is| are)?)\b.{0,30}\bmy\b",
            text, re.I,
        ):
            res = self._action_show_photos(session, {"of": None}, text=text,
                                           now=now, history=history)
            if res.intent_kind == "gallery":
                return res
        answer = self._files.search(session, text, now, gate=self._gate,
                                    context=history)
        return HandleResult(
            "file", None, answer.text, cards=[files_card(answer)],
            intent_kind="files", shape=answer.shape, miss=not answer.hits,
        )

    def _known_query(self, session, text, now, *, source, captured_at) -> HandleResult | None:
        """Common questions (tasks today, what's on this week, birthdays, last
        saw X, how many tasks) — keyword match + SQL + template, no model."""
        from io_assistant.query.intents import answer_intent, match_query_intent
        from io_assistant.query.pipeline import QueryAnswer, RecordRef

        qi = match_query_intent(text)
        if qi is None:
            return None
        _emit("Searching your memory", text)
        resolver = EntityResolver(session, self._embedder, self._config.resolver)
        ans = answer_intent(session, qi, now, resolver=resolver)
        if ans is None:
            return None                      # a list name that matches nothing: route as usual
        self._log_utterance(session, text=text, source=source, captured_at=captured_at,
                                resolved_intent="query")
        refs = [RecordRef(record_id=r.id, kind=r.kind, domain=r.domain, title=r.title,
                          status=r.status, when=r.occurred_at, due=r.due_at)
                for r in (session.get(m.Record, i) for i in ans.record_ids) if r is not None]
        qa = QueryAnswer(text=ans.text, shape="markdown", n_rows=len(refs),
                         source_record_ids=[r.record_id for r in refs], list_records=refs)
        return HandleResult("query", None, ans.text, cards=query_cards(session, qa),
                            intent_kind="answer", shape="markdown")

    def _everything_precheck(self, session, text, now, entities, *, source,
                             captured_at, history) -> HandleResult | None:
        """"I need everything I have on Marlow & Finch": search the user's
        files (text + tags) first; deterministic shape match, no model to
        route. Files hit and memory knows nothing named -> the file answer
        (no planner call). Memory knows the name too -> both, memory first.
        No file hit -> None, memory answers as before."""
        from io_assistant.files.cards import files_card
        from io_assistant.files.everything import everything_subject

        if not (self._config.files.enabled and self._gate is not None):
            return None
        subject = everything_subject(text)
        if subject is None:
            return None
        _emit("Searching your files", subject)
        answer = self._files.search(session, f"all my files on {subject}", now,
                                    gate=self._gate, context=history)
        if not answer.hits:
            return None
        found = HandleResult("file", None, answer.text, cards=[files_card(answer)],
                             intent_kind="files", shape=answer.shape)
        if not entities:
            session.add(m.Utterance(text=text, source=source, captured_at=captured_at,
                                    resolved_intent="file"))
            session.flush()
            return found
        mem = self._memory_precheck(session, text, now, entities, source=source,
                                    captured_at=captured_at, history=history)
        if mem is None:
            return found
        return HandleResult("query", None, f"{mem.message}\n\nIn your files:\n{found.message}",
                            cards=[*mem.cards, *found.cards], intent_kind="answer",
                            shape="markdown")

    def _memory_precheck(self, session, text, now, entities, *, source, captured_at,
                         history) -> HandleResult | None:
        """Questions about a known person / place / item, or about the user's
        own life ("what laptop do I have?"), go to memory before the planner
        and never to the file agent. Routing is regex + a name lookup
        (query/memory_route.py); an entity question is answered by a template
        over SQL (query/profile.py); a first-person one by the query pipeline
        (model plan + phrase, SQL retrieval)."""
        from io_assistant.query.memory_route import classify_memory_question
        from io_assistant.query.pipeline import QueryAnswer, RecordRef
        from io_assistant.query.profile import profile_answer

        from io_assistant.query.relation import relation_answer
        if (rel := relation_answer(session, text)) is not None:    # "what's my fiancé's name?"
            route = None
        else:
            route = classify_memory_question(text, entities)
            if route is None:
                return None
        _emit("Searching your memory", text)
        session.add(m.Utterance(text=text, source=source, captured_at=captured_at,
                                resolved_intent="query"))
        session.flush()
        if rel is not None:
            refs = [RecordRef(record_id=r.id, kind=r.kind, domain=r.domain, title=r.title,
                              status=r.status, when=r.occurred_at, due=r.due_at)
                    for r in (session.get(m.Record, i) for i in rel.record_ids) if r is not None]
            qa = QueryAnswer(text=rel.text, shape="text", n_rows=len(refs),
                             source_record_ids=[r.record_id for r in refs])
            return HandleResult("query", None, rel.text, cards=query_cards(session, qa),
                                intent_kind="answer", shape="text")
        if route.kind == "personal":
            answer = self._query.answer(session, text, now, context=history)
            _emit("Answer ready", f"{answer.n_rows} record(s) used")
            return HandleResult("query", None, answer.text,
                                cards=query_cards(session, answer),
                                intent_kind="answer", shape=answer.shape)

        ent = route.entity
        name = ent.name if ent is not None else (route.name or "")
        ans = profile_answer(session, name, ent, now,
                             question=None if route.kind in ("about", "unknown_name") else text)
        refs = [RecordRef(record_id=r.id, kind=r.kind, domain=r.domain, title=r.title,
                          status=r.status, when=r.occurred_at, due=r.due_at)
                for r in (session.get(m.Record, i) for i in ans.record_ids) if r is not None]
        qa = QueryAnswer(text=ans.text, shape="markdown", n_rows=len(refs),
                         source_record_ids=[r.record_id for r in refs], list_records=refs)
        _emit("Answer ready", f"{len(refs)} record(s) used")
        return HandleResult("query", None, ans.text, cards=query_cards(session, qa),
                            intent_kind="answer", shape="markdown")

    def _list_folder(self, session, text: str) -> HandleResult | None:
        """Deterministic folder listing ("what's in my Downloads?") — no
        route, no agent. None when it isn't one or the folder isn't found."""
        from io_assistant.files.listing import list_folder_reply, listing_folder_phrase

        phrase = listing_folder_phrase(text)
        if phrase is None:
            return None
        from io_assistant.agent.fs import FsTools
        from io_assistant.files.store import FileIndex

        index = FileIndex(lambda: session)
        tools = FsTools(self._gate, self._config.files, self._config.agent,
                        registered_keys=lambda: index.authorized_keys(session))
        reply = list_folder_reply(phrase, tools=tools, session=session,
                                  gate=self._gate, files_cfg=self._config.files)
        if reply is None:
            return None
        _emit("Reading your files", phrase)
        return HandleResult("file", None, reply, intent_kind="answer", shape="markdown")

    # ── Claude Code handoff: deterministic (coding/turn.py), no model call ──
    def _coding_turn_obj(self):
        if self._coding_turn is None:
            from io_assistant.coding.jobs import HandoffManager
            from io_assistant.coding.turn import CodingTurn

            if self.coding is None:
                self.coding = HandoffManager(self._config.coding, self._backend)
            self._coding_turn = CodingTurn(self._config, self.coding, self._coding_roots)
        return self._coding_turn

    def _coding_roots(self) -> list:
        """The folders IO may already read: the allowlist plus registered paths."""
        from pathlib import Path

        from io_assistant.files.paths import AccessGate
        from io_assistant.files.store import FileIndex

        # same reach as the agent loop (agent/__init__.build_agent)
        roots = [Path(r) for r in AccessGate(self._config.files).roots]
        s = self._session_factory()
        try:
            roots += [Path(n.path) for n in FileIndex(lambda: s).roots(s)]
        except Exception:  # noqa: BLE001 — no index, no extra roots
            pass
        return roots

    @staticmethod
    def _coding_result(r) -> HandleResult:
        return HandleResult("coding", None, r.message, pending=r.pending, cards=r.cards,
                            intent_kind=r.kind, shape="markdown", gate_kind=r.gate_kind)

    # ── Drive files: deterministic first (drive/intent.py, drive/turn.py) ──
    def _drive_t(self):
        if self._drive_turn is None:
            from io_assistant.drive.turn import DriveTurn

            self._drive_turn = DriveTurn(self.drive)
        return self._drive_turn

    def _drive_precheck(self, session, text, *, source, captured_at):
        """Patterns only, no model. None -> route as usual."""
        from io_assistant.drive.intent import parse
        from io_assistant.drive.localpaths import LocalPaths
        from io_assistant.files.paths import AccessGate

        intent = parse(text)
        if intent is None:
            return None
        _emit("Google Drive", intent.action)
        self._log_utterance(session, text=text, source=source, captured_at=captured_at,
                            resolved_intent="query", marker="drive")
        local = LocalPaths(session, self._gate or AccessGate(self._config.files),
                           self._config.files)
        return self._drive_result(self._drive_t().handle(intent, local))

    @staticmethod
    def _drive_result(r) -> HandleResult:
        from io_assistant.models_domain import ConnectCard

        return HandleResult("drive", None, r.message, pending=r.pending,
                            cards=[ConnectCard(**c) for c in r.cards],
                            intent_kind=r.kind, shape="markdown")

    # ── Gmail: deterministic first (mail/intent.py, mail/turn.py) ─────────
    def _mail(self):
        if self._mail_turn is None:
            from io_assistant.mail.turn import MailTurn

            self._mail_turn = MailTurn(self.mail, self._backend)
        return self._mail_turn

    def _mail_precheck(self, session, text, now, *, source, captured_at):
        """Patterns + the people table, no model. None → route as usual."""
        from io_assistant.mail.intent import parse

        people = [(p.canonical_name, p.aliases or [])
                  for p in session.query(m.Person.canonical_name, m.Person.aliases)]
        intent = parse(text, now.date(), people)
        if intent is None:
            return None
        if intent.that and not self._mail().last_ids:
            return None          # "archive that" with no mail listed: not about mail
        if intent.action in ("download", "send_file"):
            from io_assistant.mail.files import MailFiles

            self._mail().files = MailFiles(session, self._gate, self._config.files,
                                           folder_not_one=_folder_not_one)
        _emit("Checking Gmail", intent.action)
        self._log_utterance(session, text=text, source=source, captured_at=captured_at,
                                resolved_intent="query", marker="mail")
        return self._mail_result(self._mail().handle(intent, text))

    @staticmethod
    def _mail_result(r) -> HandleResult:
        from io_assistant.models_domain import ConnectCard, MailFilesCard

        return HandleResult("mail", None, r.message, pending=r.pending,
                            cards=[ConnectCard(**c) if c.get("type") == "connect"
                                   else MailFilesCard(**c) for c in r.cards],
                            intent_kind=r.kind, shape="markdown")

    # ── phase 4: the agent loop, from chat ────────────────────────────────
    def _agent_turn(self, text: str, history: str | None) -> HandleResult:
        """Hand the message to the agent (tools over the user's files). It
        runs in its OWN session: a paused run outlives this turn."""
        from io_assistant.agent import build_agent

        def on_step(step):
            stage = ("Google Drive" if step.name.startswith("drive_")
                     else "Reading your files" if step.name in _AGENT_READS
                     else "Changing your files")
            _emit(stage, step.summary or step.name)

        _emit("Working on your computer", text)
        session = self._session_factory()
        loop = build_agent(self._config, session, self._backend, on_step=on_step,
                           on_always=self._queue_indexing(session),
                           drive=self.drive)
        # context first, clearly marked; the user's message last (what the
        # model acts on) — so small talk doesn't replay the previous task
        history = _for_call(history, "agent")
        goal = text if not history else (
            f"Earlier conversation (context only; don't repeat or redo it):\n"
            f"{history}\n\nThe user's message now: {text}")
        with _closing_on_stop(session):
            res = loop.run(goal)
        if (res.status == "done" and not res.steps and res.grants in (None, [], ())
                and _CANNED_REFUSAL.search(res.answer or "")):
            # the agent looked at nothing and refused: it has no tool for this,
            # but the user can still be told how to do it themselves
            session.commit()
            return self._explain_turn(self._session_factory(), text, history)
        return self._agent_outcome(loop, session, res)

    @staticmethod
    def _ask_the_model(session, text: str) -> bool:
        """A question memory had nothing for, that is not about the user's own
        life (no first person, no known person/place, nothing live)."""
        from io_assistant.query.memory_route import find_known_entities
        t = (text or "").strip()
        if not _is_question_turn(t) or _WEB_LIVE.search(t) or _WEB_NEWS.search(t) or _WEB_FILEISH.search(t):
            return False
        if _SCHEDULE_Q.search(t):
            return False
        if _WEB_PERSONAL.search(t) and not _general_question(t, False):
            return False
        return not find_known_entities(session, t)

    def _explain_turn(self, session, text: str, history: str | None, *,
                      source=None, captured_at=None) -> HandleResult:
        _emit("Answering", text)
        try:
            reply = (self._backend.explain(text, context=history) or "").strip()
        except Exception:
            reply = ""
        if not reply:
            reply = "I couldn't work that one out just now. Try asking again."
        return HandleResult("unknown", None, reply, intent_kind="answer")

    def _queue_indexing(self, session):
        """After "always allow" registers a folder, index it in the background."""
        def queue(_folder):
            q = getattr(self, "_index_queue", None)
            if q is not None and self._file_index is not None:
                q.enqueue_many(n.path for n in self._file_index.stale(session))
        return queue

    def _agent_outcome(self, loop, session, res, finish=None) -> HandleResult:
        if res.status == "paused" and res.pending is not None:
            session.commit()                     # audit so far; keep the session
            p = res.pending
            pending = PendingAgent(loop=loop, session=session, finish=finish)
            if p.kind == "drive_upload":
                return HandleResult(
                    "agent", None,
                    f"I'd like to {p.detail}.\nAllow this upload?",
                    pending=pending, intent_kind="gate")
            if p.kind == "access":
                # soft ask: one line + Allow for this task / Always allow / Don't allow
                return HandleResult(
                    "agent", None,
                    f"I need access to {_tilde(p.folder)} for this — it isn't one of my "
                    "locations yet. Allow IO to work there?",
                    pending=pending, intent_kind="gate", gate_kind="access")
            return HandleResult(
                "agent", None,
                f"I'd like to make changes in {_tilde(p.folder)} — first: {_tilde(p.detail)}.\n"
                "Allow changes there for this task?",
                pending=pending, intent_kind="gate", gate_kind="grant")
        session.commit()
        msg = finish(loop) if (finish is not None and res.status == "done") else (res.answer or "Done.")
        diffs = [st.diff for st in res.steps if st.diff][:2]
        shape = "text"
        if diffs:
            shape = "markdown"
            msg += "\n\n" + "\n\n".join(f"```diff\n{d}\n```" for d in diffs)
        if res.grants and res.run_id is not None:
            msg += (f"\n\nI changed files in {', '.join(res.grants)}. "
                    f"Undo it any time: `io agent-undo {res.run_id}`.")
        return HandleResult("agent", None, msg, intent_kind="answer", shape=shape)

    # ── copy: "copy my Photos folder to Backup" — Python resolves, no model ──
    def _copy_precheck(self, text: str, history: str | None) -> HandleResult | None:
        cfg = self._config
        if not (cfg.agent.enabled and cfg.agent.writes and self._gate is not None):
            return None
        from io_assistant.agent import build_agent
        from io_assistant.agent.types import ToolCall
        from io_assistant.files.copycmd import copy_answer, parse_copy, resolve_ref

        ask = parse_copy(text)
        if ask is None:
            return None
        session = self._session_factory()
        loop = build_agent(cfg, session, self._backend,
                           on_always=self._queue_indexing(session))
        home = Path.home()

        def resolve(phrase, want_file):
            return resolve_ref(phrase, session=session, gate=self._gate, config=cfg.files,
                               home=home, tools=loop._tools, want_file=want_file)

        src = resolve(ask.src, True)
        dst = resolve(ask.dst, False) if ask.dst else None
        for ref, phrase in ((src, ask.src), (dst, ask.dst)):
            if ref is not None and ref.kind == "many":
                session.commit()
                lines = "\n".join(f"{i}. {p}" for i, p in enumerate(ref.candidates, 1))
                first = ref.candidates[0]
                return HandleResult(
                    "file", None,
                    f"“{phrase}” matches {len(ref.candidates)} places — which one?\n{lines}\n"
                    f"Tell me which, e.g. “{text.rstrip('.?! ')} (the one in {first.parent.name})”.",
                    intent_kind="unknown")
        if src.kind == "none" or (dst is not None and dst.kind == "none"):
            session.commit()
            return self._agent_turn(text, history)      # the agent can search and ask
        _emit("Changing your files", f"copy {ask.src}")
        call = ToolCall(id="copy1", name="copy", args={
            "src": src.raw or str(src.path),
            **({"dst": dst.raw or str(dst.path)} if dst is not None else {})})
        with _closing_on_stop(session):
            res = loop.run_calls(text, [call])
        label = src.raw or str(src.path)
        return self._agent_outcome(
            loop, session, res,
            finish=lambda lp: copy_answer(lp.outcomes, label,
                                          (dst.raw or str(dst.path)) if dst else None))

    # --- continue the thread (conversation/pending.py) ------------------------
    def _continuations(self) -> dict:
        return {"open_folder": self._cont_folder, "register_folder": self._cont_folder,
                "pick_person": self._cont_person, "offer_reminder": self._cont_offer}

    def _continue_ask(self, session, ask: PendingQuestion, text: str, *, history=None,
                      source="text", captured_at=None):
        """The user's message as the answer to IO's last question. A
        HandleResult when it is one (the original request continues with the
        choice filled in, no model call), None when it is a new request."""
        if ask.expired():
            return None
        if ask.handler == "fill":
            # "Add a birthday" / "Whose birthday is it, and when?" / "Ilse, May 30"
            from io_assistant.route.guards import _VERB_W
            first = (re.findall(r"[a-z']+", text.lower()) or [""])[0]
            tasky = re.search(r"\b(?:task|reminder|to-?do|todo)\b", ask.original, re.I)
            # a task's answer is a verb phrase ("renew the gym membership")
            if _is_question_turn(text) or (first in _VERB_W and not tasky) or len(text.split()) > 12:
                return None
            return self._handle_fresh(session, f"{ask.original}: {text.strip()}", source=source,
                                      captured_at=captured_at or local_now(), now=captured_at or local_now(),
                                      confirmed=False, history=history, split=False)
        if ask.handler in ("name_undo", "name_fix", "name_pick", "name_merge"):
            return self.cont_name(session, ask, text, history=history, source=source,
                                  captured_at=captured_at)
        ans = match_answer(ask, text)
        if ans is None:
            return None
        _emit("Continuing", ask.original[:60] or ask.question[:60])
        if ans.kind == "ambiguous":          # several fit: narrow the list, ask again
            subset = [ask.candidates[i] for i in ans.options]
            q = (f"Still two or more match — which one?\n{numbered_lines(subset)}"
                 "\nTell me the number.")
            again = PendingQuestion(
                handler=ask.handler, original=ask.original, question=q,
                candidates=subset, args=ask.args, turns=ask.turns + 1)
            return HandleResult("file", None, q, intent_kind="unknown", ask=again)
        handler = self._continuations().get(ask.handler)
        if handler is None:
            return None
        return handler(session, ask, ans, text, history=history, source=source,
                       captured_at=captured_at)

    def _cont_person(self, session, ask: PendingQuestion, ans, text, *, history=None,
                     source="text", captured_at=None, **_) -> HandleResult:
        """"Dan Okafor or Dan Reyes?" answered: the request carries on with the
        full name in place of the first name. No model call to read the answer."""
        if ans.kind == "no":
            return HandleResult("unknown", None, "Okay, never mind that.", intent_kind="ack")
        name = ask.candidates[ans.index or 0].value["name"]
        again = re.sub(rf"\b{re.escape(ask.args['first'])}\b", name, ask.original,
                       count=1, flags=re.I)
        res = self._handle_fresh(session, again, source=source, captured_at=captured_at,
                                 now=captured_at, confirmed=False, history=history)
        res.decision = f"{ask.args['first']} -> {name}"
        return res

    def _cont_offer(self, session, ask: PendingQuestion, ans, text, *, history=None,
                    source="text", captured_at=None, **_) -> HandleResult:
        """"Want me to set a reminder instead?" - yes stores the reminder."""
        if ans.kind != "yes":
            return HandleResult("unknown", None, "Okay.", intent_kind="ack")
        return self._handle_fresh(session, ask.args["text"], source=source,
                                  captured_at=captured_at, now=captured_at,
                                  confirmed=False, history=history, split=False)

    def _cont_folder(self, session, ask: PendingQuestion, ans, text, **_) -> HandleResult:
        from io_assistant.files.command import FileCommand

        if ans.kind in ("no",):
            if ask.quiet:              # nothing was asked: "no ..." is a new request
                return None
            return HandleResult("file", None, "Okay — I won't open anything.",
                                intent_kind="ack")
        cand = ask.candidates[ans.index or 0]
        path = cand.value["path"]
        if ask.handler == "register_folder":
            res = self._file_register(session, FileCommand(
                "register", path=path, verb=ask.args.get("verb"),
                rearrange=bool(ask.args.get("rearrange"))))
        else:
            res = self._file_open(session, FileCommand("open", path=path))
        res.decision = f"{ask.original or 'folder'} → {path}"
        return res

    def _file_open(self, session, cmd) -> HandleResult:
        from io_assistant.files.cards import gallery_card
        from io_assistant.files.command import resolve_folder
        from io_assistant.files.gallery import open_folder
        from io_assistant.files.paths import AccessDenied

        target = None
        if cmd.path:
            try:
                target = self._gate.resolve(cmd.path)
            except AccessDenied as e:
                return HandleResult("file", None,
                                    f"I can't open that: {e.reason}.",
                                    intent_kind="error")
        else:
            res = resolve_folder(cmd.phrase or "", session, self._gate,
                                 self._config.files)
            if res.kind == "one":
                target = res.path
            else:
                msg, ask = _folder_not_one(
                    res, "open", handler="open_folder",
                    original=cmd.original or cmd.phrase or "", where=self._looked_in())
                return HandleResult("file", None, msg, intent_kind="unknown",
                                    miss=res.kind == "none", ask=ask)
        try:
            card = open_folder(session, target, gate=self._gate,
                               index=self._file_index, config=self._config.files,
                               index_queue=getattr(self, "_index_queue", None))
        except AccessDenied as e:
            return HandleResult("file", None, f"I can't open that: {e.reason}.",
                                intent_kind="error")
        # "pull it up" / "that's the one" next turn opens this folder again (no model)
        here = PendingQuestion(handler="open_folder", original=cmd.original or str(target),
                               question="", quiet=True,
                               candidates=[Candidate("1", f"{target.name} ({target.parent})",
                                                     {"path": str(target)})])
        return HandleResult(
            "file", None,
            f"Opening {target.name} ({target}) — {card.count} item(s).",
            cards=[gallery_card(card)], intent_kind="gallery", shape="text", ask=here)

    def _looked_in(self) -> list[str]:
        """Where a folder search walks: the allowed roots, then registered folders."""
        return [_tilde(str(r)) for r in self._gate.roots]

    def _file_register(self, session, cmd) -> HandleResult:
        from io_assistant.files.command import resolve_register_target
        from io_assistant.files.paths import AccessDenied

        target = None
        if cmd.path:
            try:
                target = self._gate.resolve(cmd.path)
            except AccessDenied as e:
                return HandleResult("file", None,
                                    f"I can't read that: {e.reason}.",
                                    intent_kind="error")
        else:
            res = resolve_register_target(cmd.phrase or "", session, self._gate,
                                          self._config.files)
            if res.kind == "one":
                target = res.path
            else:
                msg, ask = _folder_not_one(
                    res, "index", handler="register_folder",
                    original=cmd.original or cmd.phrase or "",
                    args={"verb": cmd.verb, "rearrange": cmd.rearrange})
                return HandleResult("file", None, msg, intent_kind="unknown",
                                    miss=res.kind == "none", ask=ask)
        try:
            result = self._file_index.register(session, target, self._gate,
                                               self._config.files)
        except AccessDenied as e:
            return HandleResult("file", None, f"I can't read that: {e.reason}.",
                                intent_kind="error")
        for node in self._file_index.stale(session):
            self._indexer.index_path(session, Path(node.path), gate=self._gate)
        where = f" ({target})" if not cmd.path else ""
        msg = f"Indexed {target.name}{where} — {result.discovered} file(s)."
        if cmd.rearrange or (cmd.verb or "") in ORGANISE_VERBS:
            msg += (" I index and tag files so you can find them; I never move "
                    "or rename them, so the folder itself is unchanged.")
        return HandleResult("file", None, msg, intent_kind="ack")

    def _summarize(self, session, result: PersistResult) -> str:
        by_id = {
            r.id: r
            for r in session.query(m.Record)
            .filter(m.Record.id.in_(result.record_ids))
            .all()
        }
        clauses: list[str] = []
        for rid in result.record_ids:
            rec = by_id.get(rid)
            if rec is None:
                continue
            clause = f'{rec.kind} "{rec.title}"'

            names = [
                n
                for (n,) in session.query(m.Person.canonical_name)
                .join(m.RecordPerson, m.RecordPerson.person_id == m.Person.id)
                .filter(m.RecordPerson.record_id == rid)
                .all()
            ]
            if names:
                clause += f"; people: {', '.join(names)}"

            places = [
                n
                for (n,) in session.query(m.Place.name)
                .join(m.RecordPlace, m.RecordPlace.place_id == m.Place.id)
                .filter(m.RecordPlace.record_id == rid)
                .all()
            ]
            if len(places) == 1:
                clause += f"; place: {places[0]}"
            elif len(places) > 1:
                clause += f"; places: {', '.join(places)}"

            if rec.due_at is not None:
                clause += f"; due {to_local(rec.due_at).date()}"

            clauses.append(clause)

        return " | ".join(clauses)
