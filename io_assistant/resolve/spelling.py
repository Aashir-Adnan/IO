"""Spell-out corrections, parsed deterministically (no model).

"no, it's A-L A-M-E-E-R" / "spell it: A L A M E E R" / "it's spelled Al Ameer" /
"A as in Alpha, L as in Lima" / "ay el ay em double ee are" -> ``Spelling("Al Ameer")``.

``parse_spelling`` is deliberately conservative: it runs on every message, so
it answers only when the message carries a correction cue ("spell", "I meant",
"no, it's", "should be", "the name is") or is nothing but a run of letters.
Plain "it's Friday" is not a correction.

Limits (shortcut): one flat run of single letters with no "space" word and no
hyphen groups is read as ONE word ("A L A M E E R" -> "Alameer"); the user says
"space" or hyphenates to get two. Letter names ("ay", "bee") only count with a
spell cue or in a run of 3+.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["Spelling", "parse_spelling", "looks_like_name"]


@dataclass(frozen=True)
class Spelling:
    name: str               # the intended string, e.g. "Al Ameer"
    spelled: bool           # came from letters / "spelled": no similarity check needed


_NATO = {w: w[0] for w in (
    "alpha alfa bravo charlie delta echo foxtrot golf hotel india juliet juliett kilo lima mike "
    "november oscar papa quebec romeo sierra tango uniform victor whiskey whisky yankee zulu").split()}
_NATO["xray"] = "x"
# What Whisper writes for a spoken letter.
_NAMES = {"ay": "a", "bee": "b", "be": "b", "see": "c", "sea": "c", "cee": "c", "dee": "d",
          "ee": "e", "eff": "f", "ef": "f", "gee": "g", "aitch": "h", "eye": "i", "jay": "j",
          "kay": "k", "el": "l", "ell": "l", "em": "m", "en": "n", "oh": "o", "pee": "p",
          "cue": "q", "queue": "q", "are": "r", "ar": "r", "ess": "s", "es": "s", "tee": "t",
          "tea": "t", "you": "u", "vee": "v", "ex": "x", "why": "y", "wye": "y", "zee": "z",
          "zed": "z", "dubya": "w"}

_SPELL_CUE = re.compile(r"\b(?:spell(?:ed|ing|s)?|letters?)\b", re.I)
_STRONG = re.compile(
    r"\b(?:i\s+meant|i\s+mean|should\s+(?:be|say)|the\s+(?:right\s+)?(?:name|spelling)\s+is|"
    r"name\s+is|correction|it'?s\s+actually|actually\s+it'?s|it\s+is\s+actually)\b", re.I)
_NEG = re.compile(r"^\s*(?:no|nope|nah|wrong|not\s+quite|not\s+that|sorry)\b", re.I)
_LEAD = re.compile(
    r"^\W*(?:(?:no|nope|nah|wrong|sorry|actually|well|ok|okay|um|uh|hmm|so|and|oh)\b[\s,.!:-]*)*"
    r"(?:(?:(?:it'?s|it\s+is|that'?s)?\s*(?:spelled|spelt|spelling\s+is|the\s+spelling\s+is)|"
    r"it'?s|its|it\s+is|that'?s|that\s+is|that\s+was|it\s+was|the\s+name\s+is|name\s+is|"
    r"it\s+should\s+be|should\s+be|i\s+meant|i\s+mean|i\s+said|"
    r"let\s+me\s+spell(?:\s+(?:it|that))?|spell(?:\s+(?:it|that|the\s+name))?|"
    r"here'?s\s+how\s+(?:you|to)\s+spell\s+it|it'?s\s+actually|actually)\b[\s,:.-]*)?", re.I)
_DATEISH = {"today", "tomorrow", "tonight", "yesterday", "monday", "tuesday", "wednesday",
            "thursday", "friday", "saturday", "sunday", "january", "february", "march", "april",
            "may", "june", "july", "august", "september", "october", "november", "december",
            "noon", "midnight", "morning", "evening", "afternoon", "next", "now", "later",
            "done", "fine", "ok", "okay", "good", "great", "right", "true", "false", "yes", "no"}
_NAME_WORD = re.compile(r"^[A-Za-z][A-Za-z'’\-.]*$")


def looks_like_name(s: str, *, strict_case: bool = True) -> bool:
    ws = s.split()
    if not 1 <= len(ws) <= 4 or len(s) > 40:
        return False
    if any(not _NAME_WORD.match(w) or w.lower().strip(".") in _DATEISH for w in ws):
        return False
    return not strict_case or all(w[0].isupper() for w in ws)


def _letter_token(tok: str, names_ok: bool) -> list[str] | None:
    """One whitespace token as letters: 'A', 'A-L', 'a.l.', 'alpha'... or None."""
    t = tok.strip(".,;:!?").lower().replace(".", "")
    if not t:
        return None
    if re.fullmatch(r"[a-z]", t):
        return [t]
    if re.fullmatch(r"[a-z](?:-[a-z])+", t):
        return t.split("-")
    if t in _NATO:
        return [_NATO[t]]
    if names_ok and t in _NAMES:
        return [_NAMES[t]]
    if names_ok and re.fullmatch(r"(?:[a-z]+-)+[a-z]+", t) and all(p in _NAMES or len(p) == 1
                                                                  for p in t.split("-")):
        return [_NAMES.get(p, p) for p in t.split("-")]
    return None


def _expand(s: str) -> str:
    s = re.sub(r"\bdouble[\s-]+you\b", "dubya", s, flags=re.I)
    s = re.sub(r"\b([a-z])\s+(?:as\s+in|for|like)\s+[a-z]+\b",
               lambda m: m.group(1), s, flags=re.I)             # "A as in Alpha"
    s = re.sub(r"\b(?:double|twice)[\s-]+([a-z]+)\b",
               lambda m: f"{m.group(1)} {m.group(1)}", s, flags=re.I)   # "double ee"
    return s


def _letters(rest: str, names_ok: bool) -> tuple[str, str] | None:
    """(text before the letters, the spelled word(s)) for the first run of >=3
    letters in ``rest``; None when there is no such run."""
    toks = _expand(rest).replace(",", " , ").split()
    best = None
    i = 0
    while i < len(toks):
        j, words, cur, multi, spaced = i, [], [], False, False
        while j < len(toks):
            t = toks[j]
            if t == ",":
                j += 1
                continue
            if t.lower().strip(".,;:") in ("space", "break", "gap"):
                if cur:
                    words.append(cur)
                    cur = []
                spaced = True
                j += 1
                continue
            lt = _letter_token(t, names_ok)
            if lt is None:
                break
            if len(lt) > 1 or (t.endswith(".") and len(t) > 2):
                multi = True
                if cur:
                    words.append(cur)
                words.append(lt)
                cur = []
            elif not cur and words and multi and not spaced:
                words[-1].extend(lt)          # "A-M double-E R": singles join the hyphen group
            else:
                cur.extend(lt)
            spaced = False
            j += 1
        if cur:
            words.append(cur)
        n = sum(len(w) for w in words)
        # a lone "a"/"I" is a word, not a spelling: need 3+ letters
        if n >= 3 and (best is None or n > best[0]):
            if not multi and len(words) > 1 and not any(
                    t.lower() in ("space", "break", "gap") for t in toks[i:j]):
                words = [[c for w in words for c in w]]      # flat run = one word
            best = (n, i, [("".join(w)).capitalize() for w in words])
        i = max(j, i + 1)
    if best is None:
        return None
    _, i, words = best
    before = " ".join(toks[:i]).replace(" ,", ",").strip(" ,:;-")
    return before, " ".join(words)


def parse_spelling(text: str) -> Spelling | None:
    t = (text or "").strip()
    if not t or len(t) > 160:
        return None
    cue = bool(_SPELL_CUE.search(t))
    strong = bool(_STRONG.search(t))
    neg = bool(_NEG.match(t))
    rest = _LEAD.sub("", t, count=1).strip()
    had_lead = rest != t
    lead = t[: len(t) - len(rest)] if rest else t
    cue = cue or bool(_SPELL_CUE.search(lead))
    got = _letters(rest, names_ok=cue or had_lead)
    if got is not None:
        before, word = got
        # "that's Al Ameer, A-L space A-M-E-E-R": keep the given casing / breaks
        # when it is the same letters
        if before and re.sub(r"[^a-z]", "", before.lower()) == re.sub(r"[^a-z]", "", word.lower()):
            word = before
        elif before and not cue and not strong and not neg and not had_lead:
            return None                          # "meet Dan at 5 a m" is not a spelling
        elif before and not looks_like_name(before, strict_case=False):
            before = ""
        if not (cue or strong or neg or had_lead or not before):
            return None
        return Spelling(word, True)
    if not (cue or strong or neg):
        return None
    cand = rest.strip(" .,!?:;\"'")
    if cue and not strong and not looks_like_name(cand, strict_case=False):
        return None
    if not looks_like_name(cand, strict_case=not cue):
        return None
    return Spelling(" ".join(w if w[0].isupper() else w.capitalize() for w in cand.split()), cue)
