"""Cut an export down to the few sentences worth a model call. No model here.

The parsers already dropped every non-user turn. Then, per message:
  1. fenced / indented code, quoted lines ("> ...") and URLs are removed;
     a message that was nothing but code or URLs is dropped;
  2. long pastes (essays, logs, documents) are dropped whole;
  3. the rest is split into sentences, and only sentences matching a
     first-person personal-fact pattern are kept ("my wife", "I live in",
     "my birthday", "I work at", "our son", ...);
  4. near-duplicates (same words after normalizing, or contained in an
     earlier kept sentence) are dropped.
Patterns are recall-leaning on purpose: the extractor still decides what, if
anything, a kept sentence says. It just never sees the other 98%."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from io_assistant.importer.parsers import Export

__all__ = ["Candidate", "Reduction", "is_personal", "reduce_export"]

PASTE_CHARS = 2000      # a user message longer than this is a paste, not a chat turn
PASTE_LINES = 40
SENTENCE_CAP = 400

_REL = (
    r"wife|husband|partner|spouse|girlfriend|boyfriend|fianc[eé]e?|ex|"
    r"sons?|daughters?|kids?|children|child|baby|twins|"
    r"mom|mum|mother|mommy|mummy|dad|father|parents?|step\w+|"
    r"brothers?|sisters?|siblings?|"
    r"grandma|grandmother|grandpa|grandfather|grandparents?|nan|nana|granny|"
    r"aunt|auntie|uncle|cousins?|niece|nephew|in-laws?|\w+-in-law|"
    r"(?:best |close |old )?friends?|bff|neighbou?rs?|roommates?|flatmates?|housemates?|"
    r"boss|manager|colleagues?|co-?workers?|team ?mates?|mentor|cofounder|co-founder|"
    r"doctor|dentist|therapist|landlord|"
    r"dogs?|cats?|pets?|puppy|kitten"
)
_THING = (
    r"birthday|anniversary|wedding|name|job|career|company|employer|team|startup|"
    r"business|school|university|uni|college|degree|major|course|thesis|"
    r"hometown|home|house|flat|apartment|address|neighbou?rhood|city|"
    r"car|bike|phone|laptop|"
    r"favou?rites?|hobby|hobbies|diet|allerg(?:y|ies)|religion|"
    r"salary|rent|mortgage|savings|loan|"
    r"health|condition|diagnosis|medication|surgery|"
    r"family|kids?|children|wife|husband|partner"
)
_PATTERNS = [
    rf"\bmy ({_REL})\b",
    rf"\bour ({_REL}|{_THING})\b",
    rf"\bmy ({_THING})\b",
    r"\bI (?:live|lived|have lived|moved|relocated|grew up|was born|was raised|work|worked|"
    r"have worked|study|studied|teach|taught|graduated|retired|married|got married|"
    r"got engaged|got divorced|own|drive|play|support|volunteer|go to|went to)\b",
    r"\bI(?:'m| am) (?:from|based in|living in|moving to|working (?:at|for|as|on)|"
    r"studying|allergic|vegetarian|vegan|pescatarian|diabetic|pregnant|married|"
    r"divorced|single|engaged|retired|a (?:fan|member)|an? (?!bit\b|little\b|lot\b|total\b|"
    r"complete\b|beginner\b|newbie\b|noob\b)\w+(?: \w+)? (?:at|in|for|by|from|who)\b|"
    r"an? (?:\w+ )?(?:engineer|developer|designer|teacher|doctor|nurse|student|lawyer|"
    r"manager|accountant|consultant|founder|ceo|cto|scientist|researcher|writer|artist|"
    r"musician|analyst|architect|chef|pilot|parent|dad|mom|mum|father|mother))\b",
    r"\bI(?:'m| am) \d{1,3}(?: years old| yo\b|\b)",
    r"\bI (?:love|hate|prefer|enjoy|can't stand|don't eat|do not eat|never eat)\b",
    r"\bwe (?:live|moved|got married|married|have (?:a|an|two|three|four|\d+) "
    r"(?:kids?|children|sons?|daughters?|dogs?|cats?|boys|girls))\b",
    r"\bI have (?:a|an|two|three|four|\d+) (?:kids?|children|sons?|daughters?|"
    r"brothers?|sisters?|siblings|dogs?|cats?|pets?)\b",
    r"\bmy name is\b|\bcall me\b",
    r"\b[A-Z][a-z]+, my (?:" + _REL + r")\b",
]
_PERSONAL = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.IGNORECASE)

_FENCE = re.compile(r"```.*?(?:```|$)|~~~.*?(?:~~~|$)", re.DOTALL)
_URL = re.compile(r"https?://\S+|www\.\S+")
_SENT = re.compile(r"(?<=[.!?])\s+|\n+")
_NORM = re.compile(r"[^a-z0-9 ]+")


def is_personal(sentence: str) -> bool:
    return bool(_PERSONAL.search(sentence))


@dataclass
class Candidate:
    text: str
    at: datetime | None
    conversation: str = ""


@dataclass
class Reduction:
    candidates: list[Candidate] = field(default_factory=list)
    stats: dict = field(default_factory=dict)


def _strip(text: str, keep_urls: bool = False) -> tuple[str, bool, bool]:
    """(prose left, had code, had url). `keep_urls` (pasted summaries, where a
    link is a fact: "my portfolio is at ...") keeps URLs inside prose but
    still drops a line that is nothing but URLs."""
    had_code = bool(_FENCE.search(text))
    text = _FENCE.sub(" ", text)
    lines = []
    for ln in text.split("\n"):
        if ln.lstrip().startswith(">"):
            continue
        if ln.startswith(("    ", "\t")) and ln.strip():     # indented code
            had_code = True
            continue
        lines.append(ln)
    text = "\n".join(lines)
    had_url = bool(_URL.search(text))
    bare = _URL.sub(" ", text)
    if keep_urls and re.search(r"[A-Za-z]{2}", bare):
        return text.strip(), had_code, had_url
    return bare.strip(), had_code, had_url


def _norm(s: str) -> str:
    return " ".join(_NORM.sub(" ", s.lower()).split())


def reduce_export(exp: Export, *, require_personal: bool | None = None) -> Reduction:
    """`require_personal` defaults to True for chat exports and False for a
    pasted summary, where every line is already about the user."""
    if require_personal is None:
        require_personal = exp.service != "paste"
    st = {
        "conversations": len(exp.conversations),
        "total_messages": exp.total_messages,
        "user_messages": exp.user_messages,
        "user_chars": 0,
        "dropped_code": 0, "dropped_url": 0, "dropped_paste": 0,
        "dropped_no_fact": 0, "dropped_duplicate": 0,
        "kept": 0, "kept_chars": 0,
    }
    out: list[Candidate] = []
    seen_exact: set[str] = set()
    seen_bag: set[tuple] = set()
    kept_norms: list[str] = []

    turns = [(t, c.title) for c in exp.conversations for t in c.turns]
    turns.sort(key=lambda x: (x[0].at is None, x[0].at or 0))
    for turn, title in turns:
        st["user_chars"] += len(turn.text)
        prose, had_code, had_url = _strip(turn.text, keep_urls=not require_personal)
        if not prose or not re.search(r"[A-Za-z]{2}", prose):
            if had_code:
                st["dropped_code"] += 1
            elif had_url:
                st["dropped_url"] += 1
            else:
                st["dropped_no_fact"] += 1
            continue
        if len(prose) > PASTE_CHARS or prose.count("\n") > PASTE_LINES:
            st["dropped_paste"] += 1
            continue
        kept_any = False
        for sent in _SENT.split(prose):
            sent = " ".join(sent.split())
            if len(sent) < 8 or (require_personal and not is_personal(sent)):
                continue
            sent = sent[:SENTENCE_CAP]
            n = _norm(sent)
            bag = tuple(sorted(set(n.split())))
            if (n in seen_exact or bag in seen_bag
                    or any(len(n) >= 20 and n in k for k in kept_norms)):
                st["dropped_duplicate"] += 1
                kept_any = True
                continue
            seen_exact.add(n)
            seen_bag.add(bag)
            kept_norms.append(n)
            out.append(Candidate(sent, turn.at, title))
            kept_any = True
        if not kept_any:
            st["dropped_code" if had_code else "dropped_url" if had_url
               else "dropped_no_fact"] += 1
    st["kept"] = len(out)
    st["kept_chars"] = sum(len(c.text) for c in out)
    return Reduction(out, st)
