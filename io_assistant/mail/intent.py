"""Recognise a mail request without the model: patterns + the people table.

`parse` returns a `MailIntent` (validated fields only) or None, in which case
the message goes through normal routing. Dates are computed here, never by a
model."""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from io_assistant.mail.recipients import addresses_in

_MAIL = r"(?:e-?mails?|mails?|inbox|gmail)"
_HAS_MAIL = re.compile(rf"\b{_MAIL}\b", re.I)
_LISTY = re.compile(r"\b(any|anything|new|unread|latest|recent|show|check|list|did i get|"
                    r"do i have|have i got|got)\b", re.I)
_NOT_A_REQUEST = re.compile(r"^(remind|remember|note|i need to|i have to|i should|todo|"
                            r"don't let me forget)\b", re.I)
_STOP = r"(?=\s+(?:today|yesterday|this|last|past|in|about|since|on|from|saying|that)\b|[?.!,](?:\s|$)|$)"
_FROM = re.compile(rf"\bfrom\s+(?P<who>.+?){_STOP}", re.I)
_ABOUT = re.compile(r"\b(?:about|regarding|concerning|re)\s+(?P<topic>.+?)(?=\s+(?:today|yesterday|this|last|past|from|in)\b|[?.!,](?:\s|$)|$)", re.I)
_SAY = r"(?:saying|that|to\s+say|and\s+say|telling\s+(?:him|her|them)|about)"
_REPLY = re.compile(rf"^(?:please\s+)?reply\s+to\s+(?P<who>.+?)(?:'s\s+(?:e-?mail|mail|message))?"
                    rf"\s*[,:]?\s+{_SAY}\s+(?P<what>.+)$", re.I)
_COMPOSE = re.compile(rf"^(?:please\s+)?(?P<verb>draft|write|send|e-?mail)\s+"
                      r"(?:(?:an?\s+)?(?:e-?mail|mail|message|note|reply)\s+)?(?:to\s+)?"
                      rf"(?P<who>[^,:]+?)\s*[,:]?\s+{_SAY}\s+(?P<what>.+)$", re.I)
_ABOUT_Q = re.compile(r"^what\s+did\s+(?P<who>.+?)\s+(?P<verb>say|write|send|e-?mail|mail)(?:\s+me)?"
                      r"(?:\s+about(?:\s+(?P<topic>.+?))?)?"
                      r"(?:\s+in\s+(?:the|his|her|their|an?|that)\s+(?:e-?mail|mail|message))?$", re.I)
_CHANGE = re.compile(r"^(?:please\s+)?(?P<act>archive|mark)\s+(?P<rest>.+?)"
                     r"(?P<read>\s+(?:as\s+)?read)?$", re.I)
_THAT = re.compile(r"^(?:that|those|it|them|these|this)(?:\s+(?:one|ones|e-?mails?|mails?))?$", re.I)
# a question about the mail's content → the read-only question loop (mail/agent.py)
_QUESTION = re.compile(r"^(?:what|when|where|who|which|why|how|did|has|have|had|was|were|is|are|"
                       r"does|do|tell me|find|look|search|can you|could you)\b", re.I)
_LIST_START = re.compile(r"^(?:any|anything|show|check|list|did i get|do i have|have i got|got|new)\b", re.I)
_MAILED = re.compile(r"\b(?:e-?mailed|mailed)\b", re.I)
_HAS_SENDER = re.compile(r"^(?:has|have|did)\s+(?P<who>.+?)\s+(?:e-?mail(?:ed)?|mail(?:ed)?|replied|"
                         r"written|sent)\b", re.I)
_MAIL_FROM = re.compile(rf"^(?:the\s+|all\s+(?:the\s+)?|my\s+)?(?:unread\s+)?{_MAIL}\s+from\s+(?P<who>.+)$", re.I)


@dataclass
class MailIntent:
    action: str                    # list|summarize|ask|reply|draft|send|archive|mark_read
    sender: str | None = None
    to: str | None = None
    topic: list[str] = field(default_factory=list)
    unread: bool = False
    after: dt.date | None = None
    before: dt.date | None = None
    instruction: str = ""
    that: bool = False             # "archive those": the mail IO listed last
    when: str = ""                 # "today", "this week", … (for templates)


def _person(name: str, people) -> str:
    name = name.strip().strip("\"'")
    if addresses_in(name):
        return sorted(addresses_in(name))[0]
    low = name.lower()
    for canonical, aliases in people:
        names = [canonical, *(aliases or [])]
        if low in {n.lower() for n in names} or low == canonical.split()[0].lower():
            return canonical
    return name


def _when(text: str) -> str:
    m = re.search(r"\b(today|yesterday|this week|last week|this month|(?:last|past) \d{1,3} days?)\b",
                  text.lower())
    if not m:
        return ""
    w = m.group(1)
    return f"in the {w}" if w[0] == "p" or (w.startswith("last") and "day" in w) else w


def _window(text: str, today: dt.date) -> tuple[dt.date | None, dt.date | None]:
    t = text.lower()
    tomorrow = today + dt.timedelta(days=1)
    if re.search(r"\btoday\b", t):
        return today, tomorrow
    if re.search(r"\byesterday\b", t):
        return today - dt.timedelta(days=1), today
    if re.search(r"\bthis\s+week\b", t):
        return today - dt.timedelta(days=today.weekday()), tomorrow
    if re.search(r"\blast\s+week\b", t):
        start = today - dt.timedelta(days=today.weekday() + 7)
        return start, start + dt.timedelta(days=7)
    if re.search(r"\bthis\s+month\b", t):
        return today.replace(day=1), tomorrow
    m = re.search(r"\b(?:last|past)\s+(\d{1,3})\s+days?\b", t)
    if m:
        return today - dt.timedelta(days=int(m.group(1))), tomorrow
    return None, None


def parse(text: str, today: dt.date, people=()) -> MailIntent | None:
    t = " ".join((text or "").split()).rstrip("?.! ")
    if not t or _NOT_A_REQUEST.match(t):
        return None

    m = _REPLY.match(t)
    if m:
        return MailIntent("reply", sender=_person(m["who"], people), instruction=m["what"].strip())
    m = _COMPOSE.match(t)
    if m:
        action = "draft" if m["verb"].lower() in ("draft", "write") else "send"
        return MailIntent(action, to=_person(m["who"], people), instruction=m["what"].strip())

    m = _CHANGE.match(t)
    if m:
        act = m["act"].lower()
        if act == "mark" and not m["read"]:
            return None
        rest = m["rest"].strip()
        action = "archive" if act == "archive" else "mark_read"
        if _THAT.match(rest):
            return MailIntent(action, that=True)
        mf = _MAIL_FROM.match(rest)
        if mf:
            return MailIntent(action, sender=_person(mf["who"], people))
        return None

    m = _ABOUT_Q.match(t)
    if m and (_HAS_MAIL.search(t) or m["verb"].lower() in ("email", "e-mail", "mail")):
        topic = [m["topic"].strip()] if m["topic"] else []
        return MailIntent("ask", sender=_person(m["who"], people), topic=topic)

    question = bool(_QUESTION.match(t)) and not _LIST_START.match(t)
    if not (_HAS_MAIL.search(t) or (question and _MAILED.search(t))):
        return None
    after, before = _window(t, today)
    sender = _FROM.search(t) or (_HAS_SENDER.match(t) if question else None)
    about = _ABOUT.search(t)
    fields = dict(sender=_person(sender["who"], people) if sender else None,
                  topic=[about["topic"].strip()] if about else [],
                  unread=bool(re.search(r"\b(unread|new)\b", t, re.I)), after=after, before=before,
                  when=_when(t))
    if re.search(r"\bsummari[sz]e\b|\bsummary\b|\bcatch me up\b", t, re.I):
        if not (fields["sender"] or fields["topic"] or after):
            fields["unread"] = True
        return MailIntent("summarize", **fields)
    if question:
        return MailIntent("ask", **fields)
    if _LISTY.search(t) or sender or after:
        return MailIntent("list", **fields)
    return None
