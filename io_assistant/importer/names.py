"""Deterministic name candidates for a pasted summary.

The model used to both FIND and TYPE names, and found a different set each
run (the companies one run, none the next). Finding is a pattern job, so it
is code: a proper name is a capitalised run ("Mehnaz Afzal", "Mutual of
Omaha"), a model number ("ASUS TUF Dash F15", "512 GB SSD"), a quoted title,
or a word after "named"/"called". The model only labels this fixed list
(person / place / thing / organisation / other), so it can neither invent a
name nor skip one.
"""
from __future__ import annotations

import re

_TOKEN = re.compile(r"[\w][\w.+/'&-]*")
_BREAK = re.compile(r"[,;:()\[\]{}!?\"“”]|\.(?=\s|$)")
_QUOTED = re.compile(r"[\"“]([^\"”]{2,60}?)[,.]?[\"”]")
_NOISE = re.compile(r"https?://\S+|www\.\S+|\b\d{1,2}:\d{2}\s*(?:[AaPp]\.?[Mm]\.?)?")
_NAMED = re.compile(r"\b(?:named|called)\s+([A-Za-z][\w.-]*)")
_CONNECT = {"of", "de", "da", "del", "van", "von", "&"}
# capitalised words that open a sentence or are calendar words, never names
_STOP = {
    "i", "i'm", "i've", "i'd", "my", "me", "the", "a", "an", "in", "at", "on", "for", "to",
    "from", "with", "by", "and", "or", "but", "so", "if", "as", "of", "most", "our", "this",
    "that", "these", "those", "we", "he", "she", "it", "they", "his", "her", "their", "also",
    "each", "every", "some", "all", "no", "not", "when", "while", "after", "before", "during",
    "since", "until", "there", "here", "what", "who", "which", "for", "about", "around",
    "january", "february", "march", "april", "may", "june", "july", "august", "september",
    "october", "november", "december", "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday", "today", "yesterday", "tomorrow", "am", "pm",
}


def _namey(tok: str) -> bool:
    return tok[0].isupper() or bool(re.search(r"\d", tok))


def _spans(text: str) -> list[str]:
    out: list[str] = []
    for chunk in _BREAK.split(text):
        run: list[str] = []
        for tok in _TOKEN.findall(chunk) + [""]:      # "" flushes the last run
            tok = tok.rstrip(".'")
            if tok and _namey(tok):
                run.append(tok)
            elif tok.lower() in _CONNECT and run:
                run.append(tok)
            else:
                while run and (run[-1].lower() in _CONNECT):
                    run.pop()
                while run and run[0].lower() in _STOP:  # "My GitHub" -> "GitHub"
                    run.pop(0)
                while run and run[-1].lower() in _STOP:
                    run.pop()
                # drop months/years left alone ("December 2026") and bare numbers
                if run and any(re.search(r"[A-Za-z]", t) for t in run) and not (
                        all(t.lower() in _STOP or t.isdigit() for t in run)):
                    out.append(" ".join(run))
                run = []
    return out


def find_candidates(lines: list[dict]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []

    def add(name: str) -> None:
        name = name.strip(" .,'")
        if len(name) < 2 or name.lower() in _STOP or name.lower() in seen:
            return
        seen.add(name.lower())
        out.append(name)

    for ln in lines:
        text = _NOISE.sub(" , ", ln.get("text") or "")
        quoted = [q.strip() for q in _QUOTED.findall(text)]
        rest = _QUOTED.sub(" , ", text)
        found = quoted + _spans(rest)
        named = [m for m in _NAMED.findall(rest) if not m[0].isupper()]
        # keep reading order: position of each name in the line
        order = sorted(set(found + named), key=lambda n: (text.find(n), n))
        for n in order:
            add(n)
    return out
