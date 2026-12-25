"""Typo tolerance for the words rules key on (reminder cue, day words).

Deterministic (rules/llm-boundaries.md): a word that is not itself a known
word but is one edit (two for long words) from a vocabulary word becomes that
word. Only the vocabulary below is ever produced, and words under six letters
are left alone, a correction keeps the first letter, so ordinary text cannot be
rewritten into a date.
"""
from __future__ import annotations

import re

__all__ = ["fix_typos"]

_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_VOCAB = (*_DAYS, "tomorrow", "tonight", "yesterday", "morning", "afternoon", "evening",
          "weekend", "remind", "reminder", "remember")
_MONTHS = ("january", "february", "march", "april", "june", "july", "august", "september",
           "october", "november", "december")
_KNOWN = set(_VOCAB) | set(_MONTHS) | {"today", "midnight", "tomorrows", "mornings", "evenings", "weekends",
                        "reminded", "reminds", "reminding", "remembered", "monday's"}
_WORD = re.compile(r"[A-Za-z]{6,}")


def _dl(a: str, b: str) -> int:
    """Damerau-Levenshtein distance (adjacent swaps count once)."""
    d = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) + 1):
        d[i][0] = i
    for j in range(len(b) + 1):
        d[0][j] = j
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            c = 0 if a[i - 1] == b[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + c)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[-1][-1]


def _fix_word(w: str) -> str:
    low = w.lower()
    if low in _KNOWN or any(low.startswith(v) for v in _VOCAB):   # mondays, reminders
        return w
    limit = 2 if len(low) >= 8 else 1
    # a typo keeps its first letter: "december" is never "remember"
    best = min((v for v in _VOCAB if v[0] == low[0]), key=lambda v: _dl(low, v), default=None)
    if best is None:
        return w
    return best if _dl(low, best) <= limit else w


def fix_typos(text: str) -> str:
    """"remnid me ... tomorow" -> "remind me ... tomorrow"."""
    return _WORD.sub(lambda m: _fix_word(m.group(0)), text or "")

