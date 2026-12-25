"""Deterministic guards that run before any model call (rules/llm-boundaries.md).

Four things a small local model gets wrong, so Python decides them:

1. ``clarify``   — a request that names nothing to act on ("Remind me", "Add it to
   the list", "Call him tomorrow", "When is it?", "Open the folder") gets ONE short
   template question instead of a stored "Saved." or "I don't have anything on that".
   "Missing content" (nothing after "remind me") is always unclear; "dangling
   reference" (it / that / him with nothing before it) only when the conversation
   gives it no antecedent, so real follow-ups still flow to the normal path.
2. ``cannot``    — things IO has no way to do (text, call, pay, order, book, play,
   switch lights): say so plainly and, where sensible, offer a reminder instead.
   Never a stored note that reads as done.
3. ``habit``     — "can you help me keep that up" about a daily habit: offer a
   recurring reminder instead of filing the sentence.
4. ``edit``      — "make that Friday", "actually 5pm", "scratch that": edits of the
   record the previous turn created.

All patterns are anchored on the opening words of the message (an instruction to
IO), so a note that merely mentions these words is untouched.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["retracted", "fragment", "is_stub_title", "Clarify", "clarify", "Cannot", "cannot", "habit", "Edit", "parse_edit",
           "fill_pronoun", "person_pronoun", "ambiguous_first_name"]

_P = (r"^\W*(?:(?:hey\s+)?io[,:\s]+)?(?:(?:ok(?:ay)?|so|and|please|pls)[\s,]+)*"
      r"(?:(?:can|could|will|would)\s+you\s+(?:please\s+)?)?(?:please\s+)?")
_END = r"\s*(?:please|pls|for me|thanks)?\s*[.!?]*\s*$"


# --------------------------------------------------------------------- clarify
@dataclass
class Clarify:
    question: str


_EMPTY_REMIND = re.compile(
    rf"{_P}(?:remind\s+me|set\s+(?:a|an|me\s+a)\s+reminder|add\s+(?:a\s+)?(?:reminder|task|to-?do)|"
    rf"create\s+(?:a\s+)?(?:reminder|task)|new\s+reminder|don'?t\s+let\s+me\s+forget){_END}", re.I)
_EMPTY_NOTE = re.compile(
    rf"{_P}(?:make\s+a\s+note|take\s+a\s+note|note\s+(?:this|that|it)(?:\s+down)?|"
    rf"remember\s+(?:this|that|it)|write\s+(?:this|that|it)\s+down|save\s+(?:this|that|it)){_END}", re.I)
_EMPTY_LIST = re.compile(
    rf"{_P}(?:add|put)\s+(?:something|stuff|things?|it|that|this|these|those|them)?\s*"
    rf"(?:to|on|onto|in|into)\s+(?:the|my|a)\s+(?:[\w-]+\s+){{0,2}}?(?:list|groceries|to-?dos?){_END}",
    re.I)
_LIST_PRONOUN = re.compile(r"\b(?:it|that|this|these|those|them)\b", re.I)
_PERSON_ACT = re.compile(
    rf"{_P}(?:call|phone|ring|text|message|email|e-mail|ask|tell|remind|see|visit|meet|invite|"
    rf"thank|congratulate|send\s+(?:a\s+)?\w+\s+to)\s+(?P<pro>him|her|them)\b", re.I)
_BARE_Q = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|so|and|but)[\s,]+)*(?:when|where|what|who|how\s+much|how\s+many|which|why)"
    r"(?:'s|\s+(?:is|was|are|were|does|did))\s+(?P<pro>it|that|this|he|she|they|the\s+(?:thing|one))"
    r"(?:\s+(?:again|happening|on|at|for|called))?\s*\??\s*$", re.I)
_BARE_FILE = re.compile(
    rf"{_P}(?:open|show(?:\s+me)?|find|delete|move|copy|rename|send)\s+"
    r"(?:(?:the|that|this|a|my)\s+(?P<noun>folder|directory|file|document|doc|picture|photo|image|pdf|"
    r"spreadsheet)s?|(?P<it>it|that|this))\s*(?:please|for me)?\s*[.!?]*\s*$", re.I)

PERSON_PRONOUN = re.compile(r"\b(?:him|her|them)\b", re.I)


def clarify(text: str, *, has_history: bool = False, has_person: bool = False) -> Clarify | None:
    """One short question, or None when the request names enough to act on.

    ``has_history``: this chat already has an earlier turn (so "it"/"that" may
    refer to it). ``has_person``: a known person was named in the last turns
    (so "him" can be filled in; see ``fill_pronoun``)."""
    t = (text or "").strip()
    if not t:
        return None
    if _EMPTY_REMIND.match(t):
        return Clarify("What should I remind you about, and when?")
    if _EMPTY_LIST.match(t):
        if _LIST_PRONOUN.search(t) and has_history:
            return None                      # "add it to the list" after a suggestion
        return Clarify("What should I add to the list?")
    if _EMPTY_NOTE.match(t):
        return None if has_history else Clarify("What should I note down?")
    m = _PERSON_ACT.match(t)
    if m and not has_person and not has_history:
        if re.match(rf"{_P}send\b", t, re.I):
            return Clarify("What should I send, and to whom?")
        return Clarify(f"Who do you mean by “{m.group('pro').lower()}”?")
    m = _BARE_Q.match(t)
    if m and not has_history:
        return Clarify(f"What do you mean by “{m.group('pro').lower()}”?")
    m = _BARE_FILE.match(t)
    if m and not has_history:
        what = (m.group("noun") or "file").lower()
        return Clarify(f"Which {what} do you mean?")
    return None


def person_pronoun(text: str) -> bool:
    return bool(PERSON_PRONOUN.search(text or ""))


_NOT_POSSESSIVE = frozenset(
    "tomorrow today tonight later now on at about that this to in for if when and but with "
    "after before next every a the it so then too as because since".split())


def fill_pronoun(text: str, name: str) -> str:
    """"when's my appointment with her?" + "Priya Nair" -> "... with Priya Nair?".
    Only him/her/them/his are replaced, once each; "her" before a noun is a
    possessive ("her birthday" -> "Priya Nair's birthday")."""
    def sub(m: re.Match) -> str:
        w = m.group(0).lower()
        rest = text[m.end():].lstrip()
        nxt = re.match(r"[a-z]+", rest, re.I)
        if w == "his" or (w == "her" and nxt and nxt.group(0).lower() not in _NOT_POSSESSIVE):
            return f"{name}'s"
        return name
    return re.sub(r"\b(?:him|her|them|his)\b", sub, text, count=1, flags=re.I)


# ---------------------------------------------------------------------- cannot
@dataclass
class Cannot:
    reply: str                 # plain "I can't ..." sentence (no offer)
    offer: str | None = None   # "Remind me to ..." — what IO can do instead


# a time word on a message/call/pay request makes it a note to self, not a command
_FUTURE = re.compile(
    r"\b(?:tomorrow|tonight|later|next\s+\w+|this\s+(?:evening|afternoon|weekend|week)|on\s+(?:mon|tues|wednes|"
    r"thurs|fri|satur|sun)day|in\s+\w+\s+(?:minutes?|hours?|days?)|at\s+\d|by\s+(?:\w+day|tomorrow|the\s+\w+|\d)|every\s+\w+|"
    r"when\s+i|before\s+\w+)\b", re.I)
_NOW = r"(?:for me|right now|now|online|right away|immediately|from my (?:account|card|bank)|with my card)"

_DEVICES = (r"lights?|lamps?|tv|television|heating|heater|ac|a/c|air\s?con(?:ditioning)?|thermostat|oven|"
            r"fan|plug|kettle|coffee\s+machine|blinds|curtains|garage|door|speakers?|volume|brightness|"
            r"wi-?fi|bluetooth")
_TABLE: list[tuple[str, re.Pattern, str, bool, bool]] = [
    # (name, pattern, "I can't ..." sentence, offer a reminder?, a time word turns it into a note to self)
    ("devices",
     re.compile(rf"{_P}(?:(?:turn|switch|shut|power)\s+.{{0,40}}?\b(?:on|off|up|down)\b.{{0,40}}?\b(?:{_DEVICES})\b"
                rf"|(?:turn|switch|shut|power)\s+(?:the\s+|my\s+)?(?:\w+\s+)?(?:{_DEVICES})\s+(?:on|off|up|down)\b"
                                rf"|(?:dim|brighten)\s+the\b|(?:lock|unlock)\s+the\s+(?:front\s+|back\s+)?(?:door|car|house)\b"
                rf"|set\s+the\s+(?:thermostat|heating|temperature)\b)", re.I),
     "I can't control lights or other devices; I'm not connected to any smart-home gear.", False, False),
    ("messages",
     re.compile(rf"{_P}(?:(?:text|sms|whatsapp|dm|message)\s+(?!me\b|from\b|about\b|that\b|this\b)\S+"
                rf"|send\s+(?:a\s+|an\s+)?(?:\w+\s+)?(?:text|sms|whatsapp|dm|message)\s+to\b)", re.I),
     "I can't send texts or messages; I'm not connected to your phone or chat apps.", True, True),
    ("calls",
     re.compile(rf"{_P}(?:(?:call|phone|ring|dial)\s+.+?\b{_NOW}\s*[.!?]*$"
                r"|^\W*(?:can|could|will|would)\s+you\s+(?:please\s+)?(?:call|phone|ring|dial)\b\s+\S"
                rf"|make\s+a\s+(?:phone\s+)?call\b)", re.I),
     "I can't make phone calls.", True, True),
    ("pay",
     re.compile(rf"{_P}(?:(?:pay|settle)\s+.+?\b{_NOW}\s*[.!?]*$"
                r"|(?:transfer|wire|send)\s+(?:me\s+)?(?:[$£€]\s?\d|\d[\d,.]*\s*(?:dollars|pounds|rupees|euros|usd|gbp|pkr)\b"
                r"|(?:some\s+)?money\b)|(?:pay|transfer)\s+.*\b(?:bill|invoice|rent|fine|tax)\b.*\bonline\b)", re.I),
     "I can't make payments or move money.", True, True),
    ("order",
     re.compile(rf"{_P}(?:(?:order|get|grab)\s+(?:me|us)\s+.+|order\s+.+?\bonline\b|order\s+(?:a|an|some)\s+(?:\w+\s+){{0,2}}"
                r"(?:pizza|food|takeaway|takeout|burger|dinner|lunch|coffee|groceries|delivery)\b"
                r"|(?:call|get|book|order|hail)\s+(?:me\s+)?(?:an?\s+)?(?:uber|taxi|cab|lyft|ride)\b)", re.I),
     "I can't place orders or book rides; I'm not connected to any shops or delivery apps.", True, False),
    ("book",
     re.compile(rf"{_P}(?:book|reserve)\s+(?:me\s+|us\s+)?(?:an?\s+|the\s+)?(?:\w+\s+){{0,3}}?"
                r"(?:flights?|hotel|room|table|tickets?|train|seat|restaurant|holiday|trip|cab|taxi|ride)\b", re.I),
     "I can't book flights, tables or tickets; I'm not connected to any booking service.", True, False),
    ("social",
     re.compile(rf"{_P}(?:(?:post|tweet|share|upload|put)\b.{{0,60}}\b(?:on|to)\s+(?:my\s+)?(?:instagram|insta|facebook|fb|"
                r"twitter|x|tiktok|linkedin|threads|snapchat|reddit|youtube|social(?:\s+media)?|my\s+story)\b"
                r"|(?:tweet|instagram|post)\s+(?:that|this|about)\b)", re.I),
     "I can't post to social media; I'm not connected to any of your accounts.", True, True),
    ("accounts",
     re.compile(rf"{_P}(?:cancel|unsubscribe\s+(?:me\s+)?from|renew|upgrade|downgrade|pause)\s+(?:my\s+|the\s+)?(?:\w+\s+){{0,3}}?"
                r"(?:subscription|membership|plan|contract|account|policy)\b(?!.*\b(?:task|reminder|note)\b)"
                r"|sign\s+(?:me\s+)?up\s+(?:for|to)\b", re.I),
     "I can't change subscriptions or accounts for you; I'm not connected to those services.", True, True),
    ("trade",
     re.compile(rf"{_P}(?:buy|sell|trade|short)\s+(?:me\s+)?(?:\d[\d,.]*\s+|some\s+|a\s+few\s+)?(?:\w+\s+)?"
                r"(?:shares?|stocks?|bitcoin|btc|ethereum|eth|crypto|options|bonds?|etfs?)\b"
                r"|(?:buy|purchase|order)\s+.+?\b(?:online|for\s+me|on\s+amazon|on\s+ebay|right\s+now)\b"
                r"|purchase\s+\S|add\s+.+?\s+to\s+(?:my\s+)?(?:amazon\s+)?(?:basket|cart)\b", re.I),
     "I can't buy, sell or order anything; I'm not connected to any shop, bank or broker.", True, False),
    ("alarm",
     re.compile(rf"{_P}(?:(?:set|start|create|put\s+on)\s+(?:me\s+)?(?:an?\s+|the\s+|my\s+)?(?:\d+[\s-]?(?:minute|min|hour|second|sec)s?\s+)?"
                r"(?:alarm|timer|countdown|stopwatch)\b|wake\s+me(?:\s+up)?\b|snooze\b)", re.I),
     "I can't set alarms or timers or make sounds at a set time; your phone's clock app can.", True, False),
    ("device_io",
     re.compile(rf"{_P}(?:take\s+(?:a|my|the)\s+(?:photo|picture|pic|selfie|screenshot)\b|scan\s+(?:this|that|the|a|my)\b"
                r"|print\s+(?:out\s+)?(?:this|that|the|a|my)\b|record\s+(?:a\s+)?(?:video|voice\s+memo)\b"
                r"|(?:set|change|switch)\s+(?:the\s+)?(?:tv|television|radio)\b|change\s+the\s+channel\b"
                r"|check\s+(?:me\s+)?in(?:to)?\s+(?:for\s+)?(?:my|the)\s+(?:flight|hotel)\b)", re.I),
     "I can't use the camera, scanner, printer or TV, or check you in; I only work with your notes and files.",
     True, True),
    ("media",
     re.compile(rf"{_P}(?:play\s+(?:me\s+)?(?:some|a|the|my|any)\s+.+|play\s+(?:music|jazz|rock|pop|something)\b"
                r"|put\s+on\s+(?:some\s+)?\w+|(?:pause|stop|skip|resume)\s+(?:the\s+)?(?:music|song|track|podcast|video)\b)", re.I),
     "I can't play music or other media; I don't control any audio on your device.", False, True),
    ("world_clock",
     re.compile(rf"{_P}(?:add|set\s+up|show|create|put)\s+(?:me\s+)?(?:a|an|the|my)?\s*(?:world\s+clock|clock|time\s*zone|"
                r"timezone)s?\s+(?:for|in|of|showing)\s+\S", re.I),
     "I can't add clocks from chat. The Time zones widget on Home shows other cities: add it from "
     "Home → Customise, then pick the city.", False, False),
]


def _as_task(text: str, name: str) -> str:
    """The imperative, as a reminder: "Order me a pizza" -> "Remind me to order a pizza"."""
    t = re.sub(_P, "", text.strip(), count=1, flags=re.I).strip().rstrip(".!?")
    t = re.sub(rf"\s+{_NOW}$", "", t, flags=re.I)
    if name in ("order", "book"):
        t = re.sub(r"^(order|book|get|grab)\s+(?:me|us)\s+", r"\1 ", t, flags=re.I)
    return f"Remind me to {t[:1].lower() + t[1:]}" if t else ""


def cannot(text: str, *, reminder: bool = False) -> Cannot | None:
    """An instruction IO cannot carry out. ``reminder``: the message is already a
    request to be reminded (then it is a note to self and is stored as usual)."""
    t = (text or "").strip()
    if not t or reminder:
        return None
    for name, pat, sentence, offer, note_to_self in _TABLE:
        if pat.match(t):
            head = re.split(r"\s+(?:that|saying|to\s+say)\s+|:", t, maxsplit=1)[0] if name in ("messages", "social") else t
            if note_to_self and _FUTURE.search(head):
                return None
            return Cannot(sentence, _as_task(t, name) if offer else None)
    return None


# ----------------------------------------------------------------------- habit
_CADENCE = (r"(?P<cad>each\s+day|every\s+day|daily|once\s+a\s+day|every\s+(?:morning|evening|night|week|"
            r"weekday|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|each\s+(?:morning|evening|night|week))")
_HABIT = re.compile(
    rf"\b(?:should|need\s+to|ought\s+to|have\s+to|want\s+to|supposed\s+to|trying\s+to)\s+(?P<task>[^,.?!]+?)\s+{_CADENCE}\b"
    r".*\b(?:help\s+me|keep\s+(?:me\s+)?(?:on\s+track|up)|hold\s+me\s+to)\b", re.I)


def habit(text: str) -> tuple[str, str] | None:
    """(cadence, task) of a habit the user asks IO to help with, e.g.
    ("every day", "write down three good things")."""
    m = _HABIT.search(text or "")
    if not m:
        return None
    cad = re.sub(r"^each\b", "every", re.sub(r"\s+", " ", m.group("cad").lower()))
    cad = {"daily": "every day", "once a day": "every day"}.get(cad, cad)
    return cad, m.group("task").strip()


# ------------------------------------------------------------------------ edit
@dataclass
class Edit:
    kind: str                   # "when" | "drop"
    phrase: str = ""            # the date/time words of a "when" edit


_DROP_WORDS = frozenset(
    "scratch scrap delete remove cancel forget undo ignore never mind nevermind that it this last previous "
    "one the thing please just ok okay no actually sorry".split())
_DROP_VERBS = frozenset("scratch scrap delete remove cancel forget undo ignore never nevermind".split())
_DROP_REF = frozenset("that it this last previous one".split())
_WHEN = re.compile(
    r"^\W*(?:(?:no|nope|wait|oops|hmm|sorry|ah|oh)[,.!\s]+)*(?:"
    r"(?:wait|hang\s+on|i\s+meant?|correction:?|make\s+it|change\s+it\s+to|i\s+said)[,:\s]+(?:on\s+|for\s+|at\s+|to\s+)?(?P<d>.+?)"
    r"|(?:make|change|move|push|set|reschedule|switch|shift|update)\s+(?:that|it|this)\s*(?:to|for|on|until|till|at)?\s+(?P<a>.+?)"
    r"|(?:actually|rather|sorry|instead)[,\s]+(?:make\s+it\s+|let'?s\s+say\s+|say\s+|for\s+|on\s+|at\s+|to\s+)?(?P<b>.+?)"
    r"|(?:that'?s|it'?s|it\s+is|that\s+is)\s+(?:for|on|at)\s+(?P<c>.+?)"
    r")\s*[.!?]*\s*$", re.I)


def parse_edit(text: str) -> Edit | None:
    """The shape of an edit of the last-created record. The caller still checks
    the date phrase grounds and that a record exists."""
    t = (text or "").strip()
    words = re.findall(r"[a-z']+", t.lower())
    if (words and len(words) <= 8 and set(words) <= _DROP_WORDS
            and set(words) & _DROP_VERBS and (set(words) & _DROP_REF or "mind" in words)):
        return Edit("drop")
    m = _WHEN.match(t)
    if m:
        phrase = next(g for g in m.group("a", "b", "c", "d") if g)
        phrase = re.sub(r"^(?:i\s+meant?|make\s+it|it'?s|on|for|at)\s+", "", phrase, flags=re.I)
        return Edit("when", phrase)
    # a lone date right after a store ("the 28th", "oops, Tuesday at 3"): the whole
    # remainder must be one date expression; the caller requires a record the
    # previous turn stored, and that it grounds
    rest = re.sub(r"^\W*(?:(?:no|nope|wait|oops|sorry|hmm|ah|oh|actually|on|for|at|by)\b[,.!\s]*)+", "", t, flags=re.I)
    rest = re.sub(r"[\s,]*(?:please|pls|instead|then)?[\s.!?]*$", "", rest, flags=re.I)
    if rest and len(rest.split()) <= 5:
        from io_assistant.resolve.dates import _clusters
        if _clusters(rest) == [(0, len(rest))]:
            return Edit("when", rest)
    return None


# ------------------------------------------------------------ same first name
def ambiguous_first_name(text: str, names: list[str]) -> tuple[str, list[str]] | None:
    """("Dan", ["Dan Okafor", "Dan Reyes"]) when ``text`` says a first name that
    two or more known people share and names none of them in full."""
    low = (text or "").lower()
    groups: dict[str, list[str]] = {}
    for n in names:
        first = n.strip().split(" ")[0].lower()
        if len(first) >= 2 and " " in n.strip():
            groups.setdefault(first, []).append(n.strip())
    for first, full in groups.items():
        if len(full) < 2 or any(n.lower() in low for n in full):
            continue
        if re.search(rf"\b(?:called|named|new)\s+{re.escape(first)}\b", low):
            continue                       # introducing a third one
        if re.search(rf"^\W*(?:which|what|whichever)\s+(?:of\s+(?:the|my)\s+)?{re.escape(first)}s?\b|"
                     rf"\b(?:both|all|each|either|neither|the\s+two)\s+(?:of\s+(?:the|my)\s+)?{re.escape(first)}s\b"
                     rf"|\bhow\s+many\s+{re.escape(first)}s\b", low):
            continue                       # "Which Dan handles the budget?" asks the very question
        if re.search(rf"\b{re.escape(first)}(?:'?s)?\b", low):
            return full[0].split(" ")[0], sorted(full)
    return None


# ------------------------------------------------- fragments (token classes)
# A message is classified by the classes of its words, not by phrase lists:
# REF (it/that/the usual), VERB (put/check/move/remind...), WHEN (day/time words),
# FILLER (can you/please/the/on...). Only REF+VERB+WHEN+FILLER and a REF, with
# nothing earlier in the chat, has no referent: ask. Only VERB+WHEN+FILLER with
# a reminder verb names nothing to be reminded of: ask. One or two content words
# and nothing else is a bare noun: the caller looks it up or asks.
_REF = frozenset("it that this them those these one ones thing things stuff usual same there he she they him her".split())
_VERB_W = frozenset(
    "put check move change delete remove do make set add remind send show open call get take fix cancel look "
    "handle sort book bring find update see save note remember tell ask ring text email push shift drop "
    "reschedule finish start stop pick buy order write give noted remind reminder reminders ping nudge alert".split())
_FILLER_W = frozenset(
    "can could would will you please me the a an on at for to in into about with and i my just again ok okay so "
    "is was how much what when where who why up out of off over back from by as now then also too pls plz "
    "hey io thanks thank yeah yes no maybe sure".split())
_WHEN_W = frozenset(
    "today tomorrow tonight yesterday morning afternoon evening night noon midnight later soon next this week "
    "weekend month year am pm monday tuesday wednesday thursday friday saturday sunday mon tue tues wed thu thur "
    "thurs fri sat sun tmrw tmr 2morrow o'clock half past quarter".split())
# "Add a birthday": a record noun with nothing in it
_EMPTY_NOUN = {
    "birthday": "Whose birthday is it, and when?", "anniversary": "Whose anniversary is it, and when?",
    "appointment": "What's the appointment, and when?", "event": "What's the event, and when?",
    "meeting": "What's the meeting about, and when?", "task": "What's the task?", "todo": "What's the to-do?",
    "note": "What should the note say?", "entry": "What should I note down?", "item": "What should I add?",
    "contact": "Who should I add, and what should I remember about them?", "person": "Who should I add?",
    "list": "What should the list be called?", "deadline": "What's the deadline for, and when is it?",
}
_REMIND_W = frozenset("remind reminder ping nudge alert".split())


def _classes(text: str):
    from io_assistant.resolve.typos import fix_typos
    words = re.findall(r"[a-z0-9']+", fix_typos(text or "").lower())
    words = [w for w in words if not re.fullmatch(r"\d{1,2}(?::\d{2})?(?:am|pm|st|nd|rd|th)?", w)]
    content = [w for w in words if w not in _REF | _VERB_W | _FILLER_W | _WHEN_W]
    return words, content


def fragment(text: str, *, has_history: bool) -> str | None:
    """"ask:<question>" | "noun" | None (see the class comment above)."""
    t = (text or "").strip()
    if not t or len(t.split()) > 10:
        return None
    words, content = _classes(t)
    rest = [w for w in words[1:] if w not in _FILLER_W and w not in ("new", "another", "empty", "blank")]
    if (words and words[0] in ("add", "create", "make", "new", "set", "start", "save") and len(words) <= 4
            and (rest or [words[0]])[-1] in _EMPTY_NOUN and len(rest or [words[0]]) == 1):
        return "ask:" + _EMPTY_NOUN[(rest or [words[0]])[-1]]
    if not words or content:
        if (content and not has_history and len(content) <= 2 and len(words) == len(content)
                and not t.rstrip().endswith("?")
                and not any("'" in w or re.search(r"(?:ed|ing|en)$", w) for w in words)):
            return "noun"
        return None
    refs = [w for w in words if w in _REF]
    if refs and not has_history:
        return f"ask:What do you mean by “{refs[0]}”?"
    if set(words) & _REMIND_W:
        return "ask:What should I remind you about?"
    return None


_LIGHT_VERB = {"do", "remind", "note", "remember", "make", "get", "set", "add", "save", "put", "keep",
               "write", "go", "have", "start", "create"}


def is_stub_title(title: str) -> bool:
    """A record title with no content word ("remind me", "call", "that", "Noted")."""
    if not re.search(r"\w", title or ""):
        return True
    words, content = _classes(title)
    if not words:
        return False                  # a title in another script ("엄마한테 전화")
    # a real verb with its object is a task ("check email", "check it"), not a stub
    return not content and (len(words) <= 1 or all(w in _LIGHT_VERB for w in words if w in _VERB_W))


# ---------------------------------------------- a message that cancels itself
_RETRACT = re.compile(
    r"(?:^|[,.;!-]\s*|\s(?:no\s+wait|actually|wait)\s*,?\s*)"
    r"(?:(?:no\s+wait|actually|wait|oh|ah|hmm|no)[,\s]+)*"
    r"(?:forget\s+(?:it|that|about\s+it)|never\s*mind(?:\s+that)?|scratch\s+that|ignore\s+(?:that|me)|"
    r"don'?t\s+(?:bother|remind\s+me|save\s+(?:it|that)|worry\s+about\s+it)|cancel\s+that|not\s+needed)"
    r"(?:\s+(?:then|after\s+all|actually|please))?\s*[.!]*\s*$", re.I)


def retracted(text: str) -> bool:
    """"Remind me to..., no wait, forget it": the last clause takes it all back.
    A lone "never mind" is the edit path's (it may undo the last record)."""
    t = (text or "").strip()
    m = _RETRACT.search(t)
    return bool(m) and m.start() > 0 and len(t[: m.start()].split()) >= 1
