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
# a how-to / general question about email as a thing
_HOWTO_MAIL = re.compile(
    r"^(?:(?:so|ok(?:ay)?|and|quick\s+question)[,\s]+)?(?:how\s+(?:do|can|should|would|to)\b|how\s+(?:do|can)\s+you\b|"
    r"what(?:'s|\s+is|\s+are)\s+(?:a|an|the\s+(?:best|right|difference|etiquette|point))\b|why\s+(?:do|does|is|are|would)\b|"
    r"is\s+it\s+(?:safe|ok|okay|rude|normal|bad)\b|should\s+i\s+(?:ever\s+)?(?:open|click|reply|use|trust)\s+(?:a|an|any|emails?)\b|"
    r"what\s+should\s+(?:i|you)\s+(?:write|say|put)\b|tips?\s+(?:for|on)\b|can\s+you\s+explain\b)", re.I)
_OWN_BOX = re.compile(r"\b(?:my|the)\s+(?:inbox|gmail|mailbox|unread|e-?mails?\s+from)\b|\bin\s+my\s+(?:e-?mail|mail)\b", re.I)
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


# --- attachments: download / list (incoming), attach (outgoing) -------------------
_DL = re.compile(r"^(?:please\s+)?(?:download|save|get|grab|fetch)\s+(?:me\s+)?(?:all\s+(?:of\s+)?)?"
                 r"(?:the\s+|my\s+|any\s+)?(?P<kind>attachments?|pdfs?|spreadsheets?|images?|pictures?|"
                 r"photos?|docx?|documents?|files?)\b(?P<rest>.*)$", re.I)
_ATT_LIST = re.compile(r"^(?:what|which|show(?:\s+me)?|list|any|are\s+there\s+any|did\s+\w+\s+send\s+any)"
                       r"\s+(?:the\s+|new\s+|recent\s+)?attachments?\b(?P<rest>.*)$", re.I)
_ATT_HAS = re.compile(r"^(?:does|did)\s+(?:the\s+)?(?:e-?mail|mail|message)\s+(?:from\s+(?P<who>.+?)\s+)?"
                      r"(?:have|include|come\s+with|contain)\s+(?:an?\s+)?attachments?$", re.I)
_DEST = re.compile(r"\s+(?:to|into)\s+(?P<dest>(?:my\s+|the\s+|~|/).+)$", re.I)
_SRC = re.compile(r"(?:\b(?:that|which)\s+)?\b(?:from|in|of|attached\s+to)\s+(?P<who>.+?)$", re.I)
_SENT = re.compile(r"(?:\b(?:that|which)\s+|\bdid\s+)?(?P<who>.+?)\s+(?:sent|send|e-?mailed|e-?mail|mailed)\b"
                   r"(?:\s+me)?", re.I)
_KIND_EXT = {"pdf": "pdf", "spreadsheet": "xls,xlsx,csv", "image": "jpg,jpeg,png,gif,webp,heic",
             "picture": "jpg,jpeg,png,gif,webp,heic", "photo": "jpg,jpeg,png,gif,webp,heic",
             "doc": "doc,docx", "document": "doc,docx,pdf,txt,odt"}

_EXT_FILE = (r"(?:\"[^\"]+\"|(?:~|/)[^\"]*?\.[A-Za-z0-9]{1,5}|[\w\-]+(?:[.\-][\w\-]+)*\.[A-Za-z0-9]{1,5})")
_NOUN_FILE = (r"(?:[\w\-]+\s+){0,4}?(?:file|pdf|document|doc|spreadsheet|sheet|report|presentation|slides|"
              r"photo|picture|image|invoice|resume|cv|receipt|contract|statement)")
_FILE_TERM = r"(?=\s+(?:with|saying|and\s+say|and\s+tell|to)\b|$)"
_NOTE = (r"(?:\s+(?:with\s+(?:an?\s+|the\s+)?(?:note|message)(?:\s+(?:saying|that\s+says|says))?"
         r"|saying|and\s+say|and\s+tell\s+(?:him|her|them))(?:\s+(?P<what>.+))?)?$")
_SEND_FILE_B = re.compile(rf"^(?:please\s+)?(?:send|e-?mail|mail|attach)\s+(?:(?:the|my|a)\s+)?"
                          rf"(?P<file>{_EXT_FILE}|{_NOUN_FILE}){_FILE_TERM}\s+to\s+(?P<who>.+?){_NOTE}", re.I)
_SEND_FILE_A = re.compile(rf"^(?:please\s+)?(?:e-?mail|mail|send)\s+(?P<who>.+?)\s+"
                          rf"(?:(?:the|my|a)\s+(?P<file>{_EXT_FILE}|{_NOUN_FILE})|(?P<bare>{_EXT_FILE}))"
                          rf"{_FILE_TERM}{_NOTE}", re.I)
_DEFAULT_NOTE = "a short, friendly note to go with the attached file"


def _clean_who(who: str) -> tuple[str, list[str]]:
    """'Priya's email' → ('Priya', []); 'the invoice emails' → ('', ['invoice'])."""
    w = who.strip().rstrip(".?!")
    m = re.match(r"^(?P<n>.+?)['’]s\s+(?:e-?mails?|mails?|messages?)$", w, re.I)
    if m:
        return m["n"].strip(), []
    m = re.match(r"^(?:the\s+|my\s+|all\s+(?:the\s+)?)?(?P<t>.+?)\s+(?:e-?mails?|mails?|messages?)$", w, re.I)
    if m:
        return "", [m["t"].strip()]
    return re.sub(r"^(?:the\s+|an?\s+)?(?:e-?mails?|mails?)\s+from\s+", "", w, flags=re.I).strip(), []


def _source(rest: str, people) -> tuple[str | None, list[str], bool]:
    """(sender, topic, mail_signal) from the tail of an attachment request."""
    rest = rest.strip()
    signal = bool(re.search(rf"\b{_MAIL}\b|\b(?:sent|e-?mailed|mailed)\b", rest, re.I))
    for rx in (_SRC, _SENT):
        m = rx.search(rest)
        if m:
            who, topic = _clean_who(m["who"])
            return (_person(who, people) if who else None), topic, signal
    return None, [], signal


def _attachment_intent(t: str, people) -> "MailIntent | None":
    m = _ATT_HAS.match(t)
    if m:
        return MailIntent("attachments", sender=_person(m["who"], people) if m["who"] else None)
    m = _ATT_LIST.match(t)
    if m:
        sender, topic, signal = _source(m["rest"], people)
        if sender or topic:
            return MailIntent("attachments", sender=sender, topic=topic)
        return None
    m = _DL.match(t)
    if not m:
        return None
    rest, dest = m["rest"], None
    d = _DEST.search(rest)
    if d:
        dest, rest = d["dest"].strip().strip("\"'"), rest[:d.start()]
    sender, topic, signal = _source(rest, people)
    kind = m["kind"].lower()
    plural = kind.endswith("s") and not kind.endswith("ss") or bool(re.search(r"\ball\b", t, re.I))
    base = kind.rstrip("s") if kind.endswith("s") else kind
    if not (sender or topic) or not (base == "attachment" or signal):
        return None
    return MailIntent("download", sender=sender, topic=topic, dest=dest or None,
                      ext=_KIND_EXT.get(base), all=plural)


def _send_file_intent(t: str, people) -> "MailIntent | None":
    m = _SEND_FILE_B.match(t)
    file, who = (m["file"], m["who"]) if m else (None, None)
    if m is None:
        m = _SEND_FILE_A.match(t)
        if m:
            file, who = (m["file"] or m["bare"]), m["who"]
    if not m or not file or who.lower() in ("me", "myself", "us"):
        return None
    file = re.sub(r"^(?:the|my|a)\s+", "", file.strip(), flags=re.I).strip("\"'")
    what = (m["what"] or "").strip()
    asked_note = bool(re.search(r"\b(?:note|message|saying|say|tell)\b", t[m.start("file"):], re.I)) \
        and not re.search(r"\bmessage\.\w+$", file)
    return MailIntent("send_file", to=_person(who, people), files=[file],
                      instruction=what or (_DEFAULT_NOTE if asked_note and re.search(
                          r"\bwith\s+(?:an?\s+|the\s+)?(?:note|message)\s*$", t, re.I) else ""))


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
    dest: str | None = None        # download: the folder phrase, "my Documents folder"
    ext: str | None = None         # download: only this file type, "pdf"
    all: bool = False              # download: every matching email, not just the newest
    files: list[str] = field(default_factory=list)   # send_file: file names / paths as typed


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
    if _HOWTO_MAIL.match(t) and not _OWN_BOX.search(t):
        return None          # "how do I tell if an email is phishing": a how-to, not a mailbox request

    for fn in (_send_file_intent, _attachment_intent):
        got = fn(t, people)
        if got:
            return got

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
