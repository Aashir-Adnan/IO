"""Which recalled rows an answer actually used: the honest "N memories used".

The phrasing prompt carries every row that cleared the threshold (often ~100
on a lived-in memory); the card must count only the ones the answer draws on.
Deterministic (rules/llm-boundaries.md): a row counts as used when the answer
repeats its content: a name from it, or two of its content words (one for a
row of one or two content words). Word stems (first five letters) absorb
"fiancee" / "fiancée", "meeting" / "meetings". No model call.
"""
from __future__ import annotations

import re
import unicodedata

__all__ = ["cited_ids"]

_STOP = set("""
the and for with that this from have has had was were are you your yours mine our ours
they them their there here what when where which who whom how why not but all any can
will would should could about into onto over under after before then than just also
very really some more most much many each every other only own same too out off been
being did does doing done get got going gone make made note number thing things
today tomorrow yesterday week month year day time
""".split())


def _plain(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c))


def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z0-9]+", _plain(text).lower())
            if len(w) >= 3 and w not in _STOP}


def _names(text: str) -> set[str]:
    # capitalised words that don't start a sentence ("Sara Malik", "Lisbon")
    return {w.lower() for w in re.findall(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z]{2,}\b", _plain(text))
            if w.lower() not in _STOP}


def cited_ids(answer: str, rows: list[tuple[int, str]]) -> list[int]:
    """`rows` as (record_id, its text); the ids the answer used, in order."""
    said = _stems(answer)
    said_words = set(re.findall(r"[a-z]+", _plain(answer).lower()))
    out = []
    for rid, text in rows:
        st = _stems(text)
        if not st:
            continue
        need = 1 if len(st) <= 2 else 2
        if len(st & said) >= need or (_names(text) & said_words):
            out.append(rid)
    return out

