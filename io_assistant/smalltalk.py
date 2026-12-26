"""Templated replies for whole-message small talk — no model call.

Deterministic first (rules/llm-boundaries.md): "hi", "thanks", "how are you"
used to cost a route call plus an agent run. The replies are written in IO's
voice (prompts/persona.txt: short, no exclamation marks, no closing offers).

Only a WHOLE message matches (anchored, optional "IO"/"there" and trailing
punctuation): "hi, remind me to…" carries a request and falls through to the
normal pipeline.
"""
from __future__ import annotations

import re

__all__ = ["smalltalk_reply"]

_TAIL = r"(?:\s+(?:io|there|again|so much|a lot|very much|everyone))*[\s.!?,]*$"

_TEMPLATES: list[tuple[re.Pattern, str]] = [
    (re.compile(rf"^\s*good\s*morning{_TAIL}", re.I), "Morning. What do you need?"),
    (re.compile(rf"^\s*good\s*(?:afternoon|evening){_TAIL}", re.I), "Hi. What do you need?"),
    (re.compile(rf"^\s*good\s*night{_TAIL}|^\s*night\s*night{_TAIL}", re.I), "Good night."),
    # an instruction to greet ("say hello") is answered with the greeting itself
    (re.compile(rf"^\s*(?:please\s+)?(?:say\s+(?:hi+|hello+|hey+)(?:\s+to\s+me)?|greet\s+me)"
                rf"{_TAIL}", re.I), "Hello."),
    (re.compile(rf"^\s*(?:hi+|hello+|hullo|hey+|heya|hiya|yo|howdy|greetings|good\s*day|"
                rf"salaam|salam|assalam[uo]? ?alaikum){_TAIL}", re.I), "Hi. What do you need?"),
    (re.compile(rf"^\s*(?:thanks|thank\s+you|thx|ty|cheers|much appreciated|"
                rf"appreciate it|shukriya){_TAIL}", re.I), "You're welcome."),
    (re.compile(rf"^\s*(?:how\s+are\s+you(?:\s+doing)?|how'?s\s+it\s+going|"
                rf"how\s+is\s+it\s+going|what'?s\s+up|sup|how\s+have\s+you\s+been)"
                rf"{_TAIL}", re.I), "Good, thanks. What do you need?"),
    (re.compile(rf"^\s*(?:bye|goodbye|good\s*bye|see\s+(?:you|ya)(?:\s+later)?|"
                rf"later|cya){_TAIL}", re.I), "Bye."),
    # a phone call is something IO can't do; offer the reminder instead
    (re.compile(r"^\s*(?:please\s+)?(?:call|phone|ring|dial)\s+(?:my\s+)?\w+(?:\s+\w+)?\s+for\s+me\W*$",
                re.I),
     "I can't make phone calls. Say \"remind me to call ...\" and I'll keep it on your list."),
    (re.compile(rf"^\s*(?:who\s+are\s+you|what\s+are\s+you){_TAIL}", re.I),
     "I'm IO, your assistant. I remember things for you and work on your files."),
]


def smalltalk_reply(text: str) -> str | None:
    """The templated reply when ``text`` is only small talk, else None."""
    t = (text or "").strip()
    if not t or len(t.split()) > 6:
        return None
    for pattern, reply in _TEMPLATES:
        if pattern.match(t):
            return reply
    return None
