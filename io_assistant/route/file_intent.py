"""Does this turn talk about files / folders? (regex, no model)

An `unknown` plan step used to go straight to the file agent, which answers
memory questions with "I can't locate files". Now only real file language
reaches the agent; everything else gets a memory answer first."""
from __future__ import annotations

import re

_EXT = (r"txt|pdf|docx?|xlsx?|pptx?|csv|md|png|jpe?g|gif|zip|gz|tar|py|json|"
        r"mp[34]|mov|iso|log|epub|odt|ods|html?|sh")
_FILE_LANG = re.compile(
    r"\b(?:files?|folders?|director(?:y|ies)|downloads?|desktop|documents|"
    r"pdfs?|spreadsheets?|csv|screenshots?|photos?|pictures?|images?|"
    r"disk|hard\s+drive|usb|filesystem|rename|unzip|zip\s+up)\b"
    rf"|\.(?:{_EXT})\b|(?:^|\s)~/|(?:^|\s)/[\w.-]+/|\b[a-z]:\\", re.I)


def is_file_intent(text: str) -> bool:
    return bool(_FILE_LANG.search(text or ""))


def previous_turn_was_file(history) -> bool:
    """The last user turn in the formatted history ('you: ...\\nio: ...') was
    about files, so a short follow-up stays with the file agent."""
    h = str(history or "")
    users = [ln[5:] for ln in h.splitlines() if ln.startswith("you: ")]
    return bool(users) and is_file_intent(users[-1])


def stays_in_file_path(text: str, history) -> bool:
    """A short follow-up ("which one?") to a file turn."""
    t = (text or "").strip()
    short = len(t.split()) <= 4 and not _FILE_LANG.search(t)
    return short and previous_turn_was_file(history)
