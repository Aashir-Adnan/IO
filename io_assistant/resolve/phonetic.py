"""Post-ASR name repair: match transcript n-grams to known names by sound.

No model, no network. A compact Metaphone-style key (vowels dropped after the
first letter, b/p, f/v, d/t, g/k/c/q, every sibilant, doubles collapsed) plus
letter edit distance; both must agree.

Policy (``find_hits``), one place so the tests and the docs say the same thing:

* score >= REPLACE (0.92) and not a common word  -> replace silently
* ASK <= score < REPLACE, or a common word scoring >= REPLACE -> ask "Did you
  mean <Name>?"; never store the garbage and never guess
* below ASK, or n-gram shorter than 4 letters, or it already IS a known name,
  or two known names score within 0.04 of each other -> leave it alone
* a stored alias that is not a common word replaces silently (1.0): that is how
  a remembered correction ("a neice" -> Al Ameer) takes effect next time.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from rapidfuzz.distance import Levenshtein

__all__ = ["code", "similarity", "Known", "Hit", "find_hits", "apply_hits",
           "REPLACE", "ASK", "COMMON"]

REPLACE = 0.92
ASK = 0.78

COMMON = frozenset("""
a an the and or but if so as at by for in of on to up it is am are was be been do did has have had not no yes
i me my we us our you your he him his she her they them their this that these those there here who what when
where why how which will would can could should may might must shall just very too also then than now
all any some each every more most much many few other another such own same only even still again
call text email send tell ask say said get got go going come came see saw make made take took give gave
buy bought pay paid meet met remind remember forget need want like love know think look find keep put let
work home house room door car bus train plane trip flight ticket card bank money cash bill rent food lunch
dinner breakfast coffee tea water milk eggs bread rice meal meat fish fruit apple dinner party gift
day days week weeks month months year years today tomorrow tonight yesterday morning evening night noon
time hour minute monday tuesday wednesday thursday friday saturday sunday
mom mum mother dad father brother sister son daughter wife husband aunt uncle niece nephew cousin friend
boss doctor nurse dentist teacher class school office shop store market mall park gym club church
good bad new old big small little long short high low great nice fine well sure right left next last first
mean meal mere mirror near over under after before about with without from into out off down back
phone email file note list task plan idea book movie song show game
""".split())


def _norm(s: str) -> str:
    return re.sub(r"[^a-z]", "", s.lower())


def code(s: str) -> str:
    t = _norm(s)
    if not t:
        return ""
    t = re.sub(r"^(?:kn|gn|pn)", "n", t)
    t = re.sub(r"^wr", "r", t)
    t = re.sub(r"^mc", "mk", t)
    t = re.sub(r"^x", "s", t)
    t = re.sub(r"ph", "f", t)
    t = re.sub(r"(?:sch|tch|sh|ch|zh|x)", "s", t)
    t = re.sub(r"kh", "k", t)
    t = re.sub(r"c(?=[eiy])", "s", t)
    t = re.sub(r"dg", "s", t)
    t = re.sub(r"th", "t", t)
    t = re.sub(r"bh", "v", t)
    first, rest = t[0], t[1:]
    rest = re.sub(r"[aeiouywh]", "", rest)
    first = "a" if first in "aeiouy" else first
    out = []
    for ch in first + rest:
        ch = {"b": "p", "v": "f", "w": "f", "d": "t", "g": "k", "c": "k", "q": "k",
              "z": "s", "j": "s"}.get(ch, ch)
        if not out or out[-1] != ch:
            out.append(ch)
    return "".join(out)


def similarity(a: str, b: str) -> float:
    """0..1: 40% letter similarity, 60% sound-key similarity."""
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return 0.0
    letters = Levenshtein.normalized_similarity(na, nb)
    ca, cb = code(na), code(nb)
    if len(ca) < 2 or len(cb) < 2:
        return 0.0
    sound = Levenshtein.normalized_similarity(ca, cb)
    return 0.4 * letters + 0.6 * sound


@dataclass(frozen=True)
class Known:
    kind: str                   # person | place | item
    id: int
    name: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class Hit:
    start: int
    end: int
    heard: str
    name: str                   # what it becomes
    kind: str
    id: int
    canonical: str
    score: float
    action: str                 # replace | ask
    learned: bool = False       # an exact stored alias


_TOK = re.compile(r"[A-Za-z][A-Za-z'’\-]*")


def _common(s: str) -> bool:
    return all(w in COMMON for w in re.findall(r"[a-z]+", s.lower()))


def find_hits(text: str, known: list[Known]) -> list[Hit]:
    toks = [(m.start(), m.end(), m.group()) for m in _TOK.finditer(text)]
    if not toks or not known:
        return []
    low = text.lower()
    # forms: (form text, replacement, Known)
    forms: list[tuple[str, str, Known]] = []
    exact: dict[str, tuple[str, Known]] = {}
    for k in known:
        forms.append((k.name, k.name, k))
        exact[_norm(k.name)] = (k.name, k)
        parts = k.name.split()
        if k.kind == "person" and len(parts) > 1 and len(_norm(parts[0])) >= 4:
            forms.append((parts[0], parts[0], k))
            exact.setdefault(_norm(parts[0]), (parts[0], k))
    aliases = {_norm(a): k for k in known for a in k.aliases if len(_norm(a)) >= 4
               and not _common(a)}
    taken = [(m.start(), m.end()) for k in known for m in re.finditer(
        r"\b" + re.escape(k.name.lower()) + r"\b", low)]
    cands: list[Hit] = []
    for n in (3, 2, 1):
        for i in range(len(toks) - n + 1):
            s, e = toks[i][0], toks[i + n - 1][1]
            if any(s < te and ts < e for ts, te in taken):
                continue
            heard = text[s:e]
            if toks[i + n - 1][2].lower().endswith(("'s", "’s")):    # "Priyanka's"
                e -= 2
                heard = text[s:e]
            h = _norm(heard)
            if len(h) < 4:
                continue
            if h in exact:
                # same letters, different breaks ("alameer" for "Al Ameer"): fix the breaks
                k = exact[h]
                if heard != k[0]:
                    cands.append(Hit(s, e, heard, k[0], k[1].kind, k[1].id, k[1].name, 1.0, "replace"))
                continue
            if h in aliases:
                k = aliases[h]
                cands.append(Hit(s, e, heard, k.name, k.kind, k.id, k.name, 1.0, "replace", True))
                continue
            scored = sorted(((similarity(heard, f), f, r, k) for f, r, k in forms
                             if abs(len(_norm(f)) - len(h)) <= max(2, len(h) // 3)),
                            key=lambda x: -x[0])
            if not scored or scored[0][0] < ASK:
                continue
            best = scored[0]
            rival = next((x for x in scored[1:] if (x[3].kind, x[3].id) != (best[3].kind, best[3].id)), None)
            if rival is not None and best[0] - rival[0] < 0.04:
                continue                      # two names fit equally: guess neither
            score, _, repl, k = best
            action = "replace" if score >= REPLACE and not _common(heard) else "ask"
            cands.append(Hit(s, e, heard, repl, k.kind, k.id, k.name, score, action))
    cands.sort(key=lambda c: (-c.score, -(c.end - c.start)))
    chosen: list[Hit] = []
    for c in cands:
        if all(c.end <= o.start or o.end <= c.start for o in chosen):
            chosen.append(c)
    return sorted(chosen, key=lambda c: c.start)


def apply_hits(text: str, hits: list[Hit]) -> str:
    for h in sorted(hits, key=lambda h: -h.start):
        text = text[:h.start] + h.name + text[h.end:]
    return text
