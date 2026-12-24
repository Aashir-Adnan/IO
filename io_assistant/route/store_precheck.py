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

__all__ = ["is_store_statement"]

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


# an explicit ask to keep something: "remember that ...", "write down that ...",
# "be a dear and note ...", "FYI ..." (never "remember to" = a reminder, never
# "remember what/when ..." = a question)
_SAVE_CUE = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|so|please|pls|hey(?:\s+io)?|io)[\s,]+)*"
    r"(?:(?:be\s+a\s+(?:dear|star|love|pal)|do\s+me\s+a\s+favou?r)[\s,]+(?:and\s+)?)?"
    r"(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?)?(?:please\s+)?(?:just\s+)?"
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
    r"(?:[\w'-]+\s+){0,3}?(?:to-?do(?:\s+list)?|list|todo|todos|shopping|groceries|basket|notes|calendar|diary|planner)\b", re.I)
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
_LABELLED = re.compile(r"^\s*(?!(?:hey|hi|ok|okay|io|so|and|but|q|question)\b)[A-Za-z][\w'’ -]{2,40}:\s+[^/\s]\S*", re.I)


def is_store_statement(text: str) -> bool:
    t = (text or "").strip()
    if not t or len(t.split()) > 25:
        return False
    if (_SAVE_CUE.match(t) or _ADD_TO_LIST.match(t)) and not _FILESY.search(t):
        return True
    if _QUESTION.search(t) or _FILESY.search(t):
        return False
    if len(t.split()) <= 20 and (_LOCATION.search(t) or _DATE_STATEMENT.search(t)):
        return True
    return bool(_PREF.match(t) or _FAVOURITE.match(t) or _LABELLED.match(t))
