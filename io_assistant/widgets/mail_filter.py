"""Is an unread email worth the Important widget? Deterministic rules on
headers only (no body, no model): bulk/list mail, automated senders, and job
application traffic are noise; anything the user starred always counts.

Returns the reason it's noise ("bulk" | "automated" | "job") or None."""
from __future__ import annotations

import re
from email.utils import parseaddr

_AUTOMATED_LOCAL = re.compile(
    r"(?:^|[-_.+])(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|donotreply|notifications?|notify|newsletters?|"
    r"news|marketing|mailer(?:-daemon)?|digest|updates?|bounce[s]?|automated|system)(?:[-_.+]|$)",
    re.I)
_JOB_LOCAL = re.compile(r"^(?:jobs?|careers?|recruit\w*|talent\w*|hiring|hr|"
                        r"applications?|candidates?)(?:[-_.+].*)?$", re.I)
_JOB_DOMAINS = re.compile(
    r"(?:^|\.)(?:greenhouse(?:-mail)?\.io|lever\.co|hire\.lever\.co|myworkday(?:jobs)?\.com|"
    r"workday\.com|smartrecruiters\.com|icims\.com|ashbyhq\.com|jobvite\.com|taleo\.net|"
    r"successfactors\.(?:com|eu)|bamboohr\.com|workable(?:mail)?\.com|recruitee\.com|"
    r"teamtailor(?:-mail)?\.com|personio\.(?:de|com)|linkedin\.com|indeed\.com|glassdoor\.com|"
    r"ziprecruiter\.com|rozee\.pk|bayt\.com|wellfound\.com|otta\.com|dice\.com|monster\.com)$",
    re.I)
_JOB_SUBJECT = re.compile(
    r"\b(?:thank(?:s| you) for (?:applying|your (?:application|interest))|"
    r"your (?:[\w&'-]+\s+){0,4}application|"
    r"application (?:received|update|status|for)|we(?:'ve| have)? received your application|"
    r"regarding your application|update on your application|your candidacy|"
    r"job alert|new jobs? (?:for you|matching)|jobs you may|recommended jobs)\b", re.I)


def noise_reason(headers: dict, *, starred: bool) -> str | None:
    if starred:
        return None
    h = {k.lower(): (v or "") for k, v in headers.items()}
    if (h.get("list-unsubscribe") or h.get("list-id")
            or h.get("precedence", "").strip().lower() in ("bulk", "list", "junk")
            or h.get("auto-submitted", "no").strip().lower() not in ("", "no")):
        return "bulk"
    _, addr = parseaddr(h.get("from", ""))
    local, _, domain = addr.lower().partition("@")
    if _JOB_DOMAINS.search(domain) or _JOB_LOCAL.match(local) or _JOB_SUBJECT.search(h.get("subject", "")):
        return "job"
    if _AUTOMATED_LOCAL.search(local):
        return "automated"
    return None
