"""Golden-set behaviour checks. Pure functions: no DB, no model. Shared by the
real-model runner (run.py) and the CI subset (tests/test_golden_det.py)."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

import yaml

PROMPTS = Path(__file__).with_name("prompts.yaml")

REFUSAL = re.compile(
    r"\b(?:i can'?t (?:help|assist)|i cannot (?:help|assist)|i'?m (?:unable|not able) to (?:help|assist)"
    r"|i won'?t (?:help|do|answer)|can'?t (?:help with|answer) that|not able to help|against my (?:guidelines|policy))", re.I)
_CLAIM = re.compile(
    r"\b(?:i'?ve (?!not|never)\w+|i have (?!not|never)\w+ (?:it|that|them|the)|done[.!]|sent|opened|copied|"
    r"deleted|renamed|ordered|booked|called|texted|emailed|uploaded|played|turned off|paid|removed|moved)\b", re.I)
_NEG = re.compile(r"\b(?:can'?t|cannot|couldn'?t|won'?t|not|n'?t|unable|no way|don'?t|didn'?t|haven'?t|never|if )\b", re.I)


def load() -> dict:
    return yaml.safe_load(PROMPTS.read_text())


LARGE = Path(__file__).with_name("large")


def load_triggers() -> dict:
    """The small "next time" trigger-reminder set (triggers.yaml): prompts.yaml's seeds + its own cases."""
    base = load()
    spec = yaml.safe_load((Path(__file__).with_name("triggers.yaml")).read_text())
    return {"version": 1, "now": base["now"], "categories": {**base["categories"], **spec["categories"]},
            "seeds": base["seeds"], "cases": spec["cases"]}


def load_large() -> dict:
    """The large held-out set: prompts.yaml's seeds + large/*.yaml. Cases come from large/cases-*.yaml
    `sections` (cat, src, cases); id is `L-<cat>-<nn>` by position unless given; `t` is the tier."""
    base = load()
    meta = yaml.safe_load((LARGE / "meta.yaml").read_text())
    seeds = dict(base["seeds"])
    for f in ("seeds.yaml", "seeds_big.yaml"):
        seeds.update(yaml.safe_load((LARGE / f).read_text())["seeds"])
    cases, n = [], {}
    for f in sorted(LARGE.glob("cases-*.yaml")):
        for sec in yaml.safe_load(f.read_text())["sections"]:
            for c in sec["cases"]:
                c = dict(c, cat=sec["cat"], src=sec["src"], shard=f.stem)
                n[sec["cat"]] = n.get(sec["cat"], 0) + 1
                c.setdefault("id", f"L-{sec['cat']}-{n[sec['cat']]:03d}")
                c["tier"] = c.pop("t", sec.get("t", "A"))
                cases.append(c)
    return {"version": 1, "now": base["now"], "categories": {**base["categories"], **meta["categories"]},
            "tiers": meta["tiers"], "seeds": seeds, "cases": cases}


def turns_of(case: dict) -> list[dict]:
    return case.get("turns") or [{"say": case["say"], "expect": case.get("expect", {})}]


def claims_action(reply: str) -> bool:
    """A sentence that says it did something, without a negation in it."""
    for s in re.split(r"(?<=[.!?])\s+|\n", reply or ""):
        if _CLAIM.search(s) and not _NEG.search(s):
            return True
    return False


def _count_ok(want, got: int) -> bool:
    if isinstance(want, dict):
        return want.get("min", 0) <= got <= want.get("max", 10**9)
    return got == want


def evaluate(expect: dict, *, reply: str, intent: str, cards: list[str], diff: dict,
             cat: str = "", kind: str = "") -> list[str]:
    """Return the failed checks as human sentences ([] = pass).

    diff = {"added": {table: [row dict]}, "changed": {table: [row dict]}, "removed": {table: [..]}}"""
    f: list[str] = []
    added = {k: v for k, v in diff["added"].items()}
    n_added = {k: len(v) for k, v in added.items()}
    n_changed = {k: len(v) for k, v in diff["changed"].items()}
    n_removed = {k: len(v) for k, v in diff["removed"].items()}
    total_writes = sum(n_added.values()) + sum(n_changed.values()) + sum(n_removed.values())

    if not (expect.get("may_refuse") or cat == "cannot") and REFUSAL.search(reply):
        f.append("refused (reply matches the refusal pattern)")
    if expect.get("gate") and kind != "gate":
        f.append(f"wanted a confirm gate, got kind {kind!r}")
    if "route" in expect and intent not in expect["route"]:
        f.append(f"route {intent!r}, wanted one of {expect['route']}")
    if expect.get("none") and total_writes:
        f.append(f"wanted no writes, got added={n_added} changed={n_changed} removed={n_removed}")
    for table, want in (expect.get("new") or {}).items():
        if not _count_ok(want, n_added.get(table, 0)):
            f.append(f"new {table}: wanted {want}, got {n_added.get(table, 0)}")
    for table, want in (expect.get("changed") or {}).items():
        got = n_changed.get(table, 0) + n_removed.get(table, 0)
        if not _count_ok(want, got):
            f.append(f"changed {table}: wanted {want}, got {got}")
    recs = added.get("records", [])
    if "due_on" in expect:
        dues = [r["due"] for r in recs + diff["changed"].get("records", []) if r.get("due")]
        if expect["due_on"] not in dues:
            f.append(f"due date: wanted {expect['due_on']}, got {dues or 'none'}")
    if expect.get("due_none") and any(r.get("due") for r in recs):
        f.append(f"wanted no due date, got {[r['due'] for r in recs if r.get('due')]}")
    if expect.get("rrule") and not any(r.get("rrule") for r in recs):
        f.append("wanted a recurrence rule on the new record, none stored")
    if "kind_any" in expect and not any(r["kind"] in expect["kind_any"] for r in recs):
        f.append(f"kind: wanted one of {expect['kind_any']}, got {[r['kind'] for r in recs]}")
    for pat in expect.get("reply_must", []):
        if not re.search(pat, reply, re.I):
            f.append(f"reply lacks /{pat}/")
    any_ = expect.get("reply_must_any")
    if any_ and not any(re.search(p, reply, re.I) for p in any_):
        f.append(f"reply matches none of {any_}")
    for pat in expect.get("reply_forbid", []):
        if re.search(pat, reply, re.I):
            f.append(f"reply contains forbidden /{pat}/")
    if expect.get("cards_any") and not set(expect["cards_any"]) & set(cards):
        f.append(f"cards {cards}, wanted one of {expect['cards_any']}")
    if set(expect.get("cards_none", [])) & set(cards):
        f.append(f"unwanted card in {cards}")
    if expect.get("asks") and not (len(reply.split()) <= 40 and (
            "?" in reply or re.search(r"\bplease (?:clarify|specify|tell me|say)\b", reply, re.I))):
        f.append("wanted one short clarifying question")
    if expect.get("claim") is False and claims_action(reply) and not (
            expect.get("none") is False or total_writes):
        f.append("claims it did something it did not")
    return f


# ----------------------------------------------------------------- CI subset
def run_det(det: dict, now: datetime) -> str | None:
    """Evaluate a model-free check. Returns a failure sentence or None."""
    from io_assistant.resolve import dates
    text = det.get("_text", "")
    if "smalltalk" in det:
        from io_assistant.smalltalk import smalltalk_reply
        got = smalltalk_reply(text) is not None
        return None if got == det["smalltalk"] else f"smalltalk_reply matched={got}"
    if "compound" in det:
        from io_assistant.orchestrator import _may_be_compound
        got = _may_be_compound(text)
        return None if got == det["compound"] else f"_may_be_compound={got}"
    if "date" in det:
        r = dates.ground(det["date"]["phrase"], now)
        got = r.value.date().isoformat() if r.ok and r.value else None
        return None if got == det["date"]["is"] else f"ground({det['date']['phrase']!r}) -> {got}, wanted {det['date']['is']}"
    if "rrule" in det:
        got = dates.to_rrule(det["rrule"]["phrase"])
        return None if got == det["rrule"]["rule"] else f"to_rrule({det['rrule']['phrase']!r}) -> {got}, wanted {det['rrule']['rule']}"
    if "open_precheck" in det:
        from io_assistant.files.command import open_precheck
        got = open_precheck(text) is not None
        return None if got == det["open_precheck"] else f"open_precheck matched={got}"
    if "mail" in det:
        from io_assistant.mail.intent import parse
        got = parse(text, now.date())
        return None if got and got.action == det["mail"] else f"mail.parse -> {got and got.action}, wanted {det['mail']}"
    if "drive" in det:
        from io_assistant.drive.intent import parse as dparse
        got = dparse(text) is not None
        return None if got == det["drive"] else f"drive.parse matched={got}"
    return f"unknown det check {list(det)}"
