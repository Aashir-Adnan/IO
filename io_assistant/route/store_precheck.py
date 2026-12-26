"""Deterministic STORE routing for plain fact statements the model router
misfiles (rules/llm-boundaries.md, deterministic first).

"My passport is in the top drawer" was routed to FILE (then the agent) and
"Maya's birthday is March 3rd" to UNKNOWN, so neither was saved. Two narrow
statement shapes skip the router and go straight to extraction:

- location: a possessive/definite subject + is/are + a place preposition
  ("my keys are on the hook", "the wifi password is in my notebook");
- date: a possessive subject + is/are/falls + a date
  ("Maya's birthday is March 3rd", "my dentist appointment is on Tuesday").

Questions, and anything that names a folder/path (a FILE request), never match.
"""
from __future__ import annotations

import re

__all__ = ["is_store_statement", "strip_tag"]

_POSSESSOR = r"(?:my|our|the|[A-Z][\w'-]*'s|my\s+\w+'s|our\s+\w+'s)"
_SUBJECT = rf"^\s*{_POSSESSOR}\s+(?:[\w'-]+\s+){{0,3}}?(?:is|are|'s)\s+(?:still\s+|now\s+|usually\s+|always\s+)?"

_LOCATION = re.compile(
    _SUBJECT
    + r"(?:parked\s+|kept\s+|stored\s+|left\s+|hidden\s+)?"
    + r"(?:in|on|at|under|inside|behind|beside|by|above|below|next\s+to|"
    + r"on\s+top\s+of|underneath|with)\s+\S",
    re.I,
)

_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|"
          r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_WEEKDAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_DATE = (rf"(?:{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?\b"
         rf"|(?:the\s+)?\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}\b"
         rf"|{_WEEKDAY}\b|tomorrow\b|today\b|tonight\b"
         rf"|next\s+(?:week|month|year|{_WEEKDAY})\b"
         rf"|\d{{1,2}}[/.-]\d{{1,2}}(?:[/.-]\d{{2,4}})?\b)")
_DATE_STATEMENT = re.compile(
    rf"^\s*(?:my|our|the|[A-Z][\w'-]*'s|my\s+\w+'s|our\s+\w+'s)\s+(?:[\w'-]+\s+){{0,3}}?"
    rf"(?:is|are|'s|falls)\s+(?:on\s+|in\s+|this\s+)?{_DATE}",
    re.I,
)

_QUESTION = re.compile(
    r"\?\s*$|^\s*(?:where|when|what|which|who|whose|why|how|is|are|do|does|did|"
    r"can|could|will|would|should|have|has)\b",
    re.I,
)
# a folder/path means the user is talking about files: leave it to the router
_FILESY = re.compile(
    r"\b(?:folder|directory|dir|drive|documents|downloads|desktop|file|files)\b"
    r"|[~/\\]|\b[a-z]:\\",
    re.I,
)


# a polite lead before a request to IO: "could you possibly", "might I trouble you to", ...
POLITE_ASK = (r"(?:(?:can|could|would|will)\s+you\s+(?:(?:please|possibly|kindly|just|maybe|perhaps)\s+)*"
              r"|(?:might|may|could|can)\s+i\s+(?:trouble|ask|get|bother)\s+you\s+to\s+"
              r"|would\s+you\s+be\s+(?:able|willing|so\s+kind\s+as)\s+to\s+"
              r"|would\s+it\s+be\s+possible\s+(?:for\s+you\s+)?to\s+|do\s+you\s+think\s+you\s+(?:could|can)\s+"
              r"|i\s+was\s+wondering\s+if\s+you\s+(?:could|would|can)\s+|any\s+chance\s+you\s+(?:could|can)\s+)")

# an explicit ask to keep something: "remember that ...", "write down that ...",
# "be a dear and note ...", "FYI ..." (never "remember to" = a reminder, never
# "remember what/when ..." = a question)
_SAVE_CUE = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|so|please|pls|hey(?:\s+io)?|io)[\s,]+)*"
    r"(?:(?:be\s+a\s+(?:dear|star|love|pal)|do\s+me\s+a\s+favou?r)[\s,]+(?:and\s+)?)?"
    rf"(?:{POLITE_ASK})?(?:please\s+)?(?:just\s+)?"
    r"(?:remember|note(?:\s+down)?|make\s+a\s+note(?:\s+of)?|take\s+a\s+note(?:\s+of)?|write\s+(?:it\s+)?down|"
    r"jot\s+(?:it\s+)?down|keep\s+in\s+mind|log|save|store)\b"
    r"(?!\s+(?:to|me|what|when|where|who|whom|why|how|if|whether|which)\b)"
    r"(?:\s+(?:that|this|the\s+fact\s+that))?\s*:?\s*\S"
    r"|^\W*(?:fyi|for\s+the\s+record|just\s+so\s+you\s+know|heads\s+up|note\s+to\s+self)\b[\s,:]*\S", re.I)
# a polite ask to put something on a list: "any chance you could pop 'buy lightbulbs' onto my to-do?"
_ADD_TO_LIST = re.compile(
    r"^\W*(?:[^,?]{3,60},\s*)?(?:(?:hey|ok(?:ay)?|so|please|pls|io)[\s,]+)*(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?|"
    r"any\s+chance\s+you\s+(?:could|can)\s+|(?:would|do)\s+you\s+mind\s+|please\s+|i'?d\s+like\s+you\s+to\s+)?"
    r"(?:just\s+)?(?:add|put|pop|stick|throw|chuck|jot|write)(?:ing|ting|ping)?\s+.{1,60}?\s+(?:on|onto|to|in|into)\s+(?:my|the|our)\s+"
    r"(?:[\w'-]+\s+){0,3}?(?:to-?do(?:\s+list)?|list|todo|todos|shopping|groceries|basket|notes)\b", re.I)
# a first-person preference / habit / identity statement
_ADV = (r"(?:really|do|don'?t|do\s+not|no\s+longer|never|always|usually|normally|generally|kind\s+of|sort\s+of|"
        r"quite|absolutely|totally|definitely|not|still|also|actually|mostly|only|now)\s+")
_PREF = re.compile(
    rf"^\W*(?:i|i'?m|i\s+am)\s+(?:{_ADV})*"
    r"(?:(?:like|love|hate|dislike|prefer|enjoy|adore|loathe|detest|can'?t\s+stand|cannot\s+stand|avoid)"
    r"(?!\s+(?:it|that|this|them|those|you|to\s+know)\b)"
    r"|eat|drink|take\s+(?:my|the|a)|use|speak|support|work\s+(?:at|as|for|from|in|nights|days|shifts)|"
    r"live\s+(?:in|at|on|near|with)|go\s+to\s+(?:bed|the\s+gym|church)|wake\s+up|get\s+up|"
    r"allergic|intolerant|vegetarian|vegan|pescatarian|diabetic|left-?handed|right-?handed|"
    r"an?\s+(?:(?:\w+\s+)?(?:person|owl|bird|fan|lover|sleeper|riser|cook|driver)|night\s+owl|early\s+bird|introvert|extrovert)|"
    r"more\s+of\s+an?\b|\d{1,3}(?:\s+years?(?:\s+old)?)?\s*[.!]*$|used\s+to\s+(?:like|love|eat|drink|be|live|work))\b", re.I)
_FAVOURITE = re.compile(
    r"^\W*(?:my\s+)?(?:favou?rite|fave|preferred|least\s+favou?rite)\s+[\w' -]{1,30}?\s+(?:is|are|=)\s+\S", re.I)
# "Opening hours of the farmers market: Saturday 8 to 1" — a labelled fact
_LABELLED = re.compile(
    r"^\s*(?!(?:hey|hi|ok|okay|io|so|and|but|q|question|fix|translate|summari[sz]e|rewrite|correct|proofread|"
    r"reword|improve|edit|format|convert|explain|check|spell-?check|paraphrase|shorten|expand|polish|tidy)\b)"
    r"[A-Za-z][\w'’ -]{2,40}:\s+(?![\"'“‘])[^/\s]\S*", re.I)


# a trailing tag question asks for agreement, not information: "..., okay?"
_TAG = re.compile(
    r"[\s,;-]+(?:ok(?:ay)?|right|yeah|yes|alright|all\s+right|you\s+know|ya\s+know|"
    r"sounds?\s+good|cool|fine|good)\s*[?!.]*\s*$"
    r"|(?<=[.!])\s+(?:ok(?:ay)?|right|yeah|alright|all\s+right|sounds?\s+good|cool)\s*[?!.]*\s*$", re.I)


def strip_tag(text: str) -> str:
    """The statement without a trailing tag question; a real question (or a
    message that is only the tag) comes back unchanged."""
    t = (text or "").strip()
    rest = _TAG.sub("", t).rstrip()
    if rest == t or len(rest.split()) < 2 or _QUESTION.match(rest):
        return t
    return rest


# a first-person plan / event: "I'm heading to Dan's for dinner", "we'll be in
# Paris from the 3rd", "off to the dentist", "I have the board meeting at 9"
_LEAD = r"^\W*(?:(?:so|ok(?:ay)?|well|just|hey|io|right|anyway)[\s,]+)*"
_NOT_PLAN = (r"(?!(?:thinking|wondering|looking|searching|trying|hoping|feeling|asking|saying|telling|"
             r"kidding|joking|struggling|having\s+(?:trouble|issues?|problems?|a\s+(?:bad|rough|hard|tough|good|great)|"
             r"second\s+thoughts)|not\s+sure|curious|worried|scared|afraid)\b)")
_MOVE = (r"(?:off\s+(?:to|out|for)|out\s+(?:with|at|for)|away\s+(?:in|at|until|till|from)|"
         r"\w+ing\b(?:\s+(?:over|round|around|up|down|back|out|off|across|along|in))?)")
_PLAN = re.compile(
    _LEAD + r"(?:"
    # I'm / we're + -ing verb (or off to / out with ...)
    r"(?:i'?m|i\s+am|im|we'?re|we\s+are)\s+(?:just\s+|now\s+|about\s+to\s+be\s+|also\s+)?" + _NOT_PLAN + _MOVE
    # I'll / we'll / I'm going to + verb + at least two more words
    + r"|(?:i'?ll|i\s+will|we'?ll|we\s+will|(?:i'?m|im|we'?re)\s+(?:going\s+to|gonna))\s+"
      r"(?!(?:know|ask|tell|let|think|wonder|see\s*$|check\s*$|try|need|remember|find\s+out)\b)\w+\s+\S+\s+\S"
    # voice: no subject, a leading movement / errand verb
    + r"|(?:off\s+to|heading|headed|running\s+(?:over|round|out|to)|popping|going\s+to|driving|flying|meeting|"
      r"seeing|visiting|picking\s+up|dropping\s+off|grabbing|catching|having\s+(?:lunch|dinner|breakfast|drinks|coffee))\b"
    # I have / we've got + an event + a time or place
    + r"|(?:i|we)(?:'ve\s+got|\s+have\s+got|\s+have|\s+got)\s+(?!(?:a|an)\s+(?:question|idea|problem|feeling|issue)\b)"
      r"(?:(?:a|an|the|my|our)\s+)?(?:[\w'-]+\s+){0,3}?(?:at|on|this|tomorrow|tonight|next|in|with)\b"
    r")\s*\S", re.I)


def is_store_statement(text: str) -> bool:
    t = (text or "").strip()
    if not t or len(t.split()) > 25:
        return False
    if (_SAVE_CUE.match(t) or _ADD_TO_LIST.match(t)) and not _FILESY.search(t):
        return True
    t = strip_tag(t)
    if _QUESTION.search(t) or _FILESY.search(t):
        return False
    if len(t.split()) >= 3 and _PLAN.match(t):
        return True
    if len(t.split()) <= 20 and (_LOCATION.search(t) or _DATE_STATEMENT.search(t)):
        return True
    return bool(_PREF.match(t) or _FAVOURITE.match(t) or _LABELLED.match(t))
