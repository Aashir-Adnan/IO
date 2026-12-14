"""`GET /galaxy` — everything IO knows, grouped into planets.

Pure, deterministic Python over the DB (rules/llm-boundaries.md: the model
never groups, filters or ranks). Every member lands on exactly one planet:

  people  → family | work | friends | people      (classify_person)
  records → collection:<kind> | occasions (kind=event) | work (domain=job)
            | domain:<domain or "other">
  places / items / occasions → their own planet

See docs/superpowers/specs/2026-12-13-galaxy-map-design.md §2.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict

from sqlalchemy import select

from io_assistant.db import models as m
from io_assistant.galaxy.themes import PRESETS, ThemeStore, default_theme

__all__ = ["CORE_PLANETS", "build_galaxy", "classify_person"]

MEMBER_CAP = 400
EDGE_CAP = 2000

# id, label, kind, synonyms the chat matcher also accepts
CORE_PLANETS = [
    ("family", "Family", "relation", ["family", "relatives", "my family", "family members"]),
    ("friends", "Friends", "relation", ["friends", "friend", "my friends", "pals"]),
    ("work", "Work", "relation", ["work", "job", "colleagues", "coworkers", "office", "career"]),
    ("people", "People", "relation", ["people", "others", "acquaintances", "contacts"]),
    ("occasions", "Occasions & events", "entity",
     ["occasions", "occasion", "events", "event", "birthdays", "anniversaries"]),
    ("places", "Places", "entity", ["places", "place", "locations", "cities"]),
    ("items", "Items", "entity", ["items", "item", "things", "stuff", "possessions", "belongings"]),
]

_FAMILY = re.compile(
    r"\b(mother|mom|mum|mommy|mummy|mama|ammi|ammu|amma|maa|father|dad|daddy|papa|"
    r"abbu|abba|baba|parents?|sister|brother|sibling|siblings|wife|husband|spouse|"
    r"son|daughter|kids?|children|child|aunt|auntie|aunty|uncle|cousin|grandma|grandpa|"
    r"granny|grandmother|grandfather|grandparents?|nani|nana|dadi|dada|chacha|chachi|"
    r"phupho|phuppo|khala|khalu|mamu|mamoo|bhai|baji|apa|appi|bhabhi|nephew|niece|"
    r"in-law|fianc[eé]e?|stepmother|stepfather|stepsister|stepbrother|family)\b", re.I)
_WORK = re.compile(
    r"\b(colleague|coworker|co-worker|boss|manager|client|customer|teammate|team mate|"
    r"employee|employer|intern|supervisor|recruiter|cofounder|co-founder|founder|"
    r"team lead|tech lead|director|ceo|cto|hr|works with me|at work)\b", re.I)
_FRIENDS = re.compile(
    r"\b(friend|friends|buddy|bestie|bff|roommate|flatmate|housemate|classmate|"
    r"pal|girlfriend|boyfriend|partner)\b", re.I)


def classify_person(*, roles=(), notes=None, aliases=(), domains=()) -> str:
    """family > work > friends > people, from stored text and link domains."""
    text = " ".join([*(r or "" for r in roles), notes or "", *(a or "" for a in aliases)])
    if _FAMILY.search(text):
        return "family"
    if _WORK.search(text):
        return "work"
    doms = [d for d in domains if d]
    if doms and Counter(doms)["job"] * 2 > len(doms):
        return "work"
    if _FRIENDS.search(text) or "social" in doms:
        return "friends"
    return "people"


def _title(slug: str) -> str:
    return (slug or "other").replace("_", " ").strip().capitalize()


def _date(v) -> str | None:
    return v.isoformat() if v is not None else None


def build_galaxy(session, *, themes: ThemeStore | None = None,
                 member_cap: int = MEMBER_CAP, edge_cap: int = EDGE_CAP) -> dict:
    s = session
    # --- link tables, read once -------------------------------------------
    rp = s.execute(select(m.RecordPerson.record_id, m.RecordPerson.person_id,
                          m.RecordPerson.role)).all()
    rpl = s.execute(select(m.RecordPlace.record_id, m.RecordPlace.place_id)).all()
    ri = s.execute(select(m.RecordItem.record_id, m.RecordItem.item_id)).all()
    ro = s.execute(select(m.RecordOccasion.record_id, m.RecordOccasion.occasion_id)).all()
    op = s.execute(select(m.OccasionPerson.occasion_id, m.OccasionPerson.person_id,
                          m.OccasionPerson.role)).all()

    records = s.execute(select(
        m.Record.id, m.Record.kind, m.Record.domain, m.Record.title, m.Record.body,
        m.Record.occurred_at, m.Record.due_at, m.Record.status,
    )).all()
    rec_domain = {r.id: r.domain for r in records}

    weight: Counter = Counter()
    roles: dict[int, list[str]] = defaultdict(list)
    pdomains: dict[int, list[str]] = defaultdict(list)
    edges: list[tuple[str, str]] = []
    for rid, pid, role in rp:
        weight[f"person:{pid}"] += 1
        weight[f"record:{rid}"] += 1
        if role:
            roles[pid].append(role)
        pdomains[pid].append(rec_domain.get(rid))
        edges.append((f"record:{rid}", f"person:{pid}"))
    for rid, eid in rpl:
        weight[f"place:{eid}"] += 1
        weight[f"record:{rid}"] += 1
        edges.append((f"record:{rid}", f"place:{eid}"))
    for rid, eid in ri:
        weight[f"item:{eid}"] += 1
        weight[f"record:{rid}"] += 1
        edges.append((f"record:{rid}", f"item:{eid}"))
    for rid, eid in ro:
        weight[f"occasion:{eid}"] += 1
        weight[f"record:{rid}"] += 1
        edges.append((f"record:{rid}", f"occasion:{eid}"))
    for oid, pid, role in op:
        weight[f"occasion:{oid}"] += 1
        weight[f"person:{pid}"] += 1
        if role:
            roles[pid].append(role)
        edges.append((f"occasion:{oid}", f"person:{pid}"))

    buckets: dict[str, list[dict]] = defaultdict(list)

    def member(etype, eid, label, sub=None, **extra):
        mid = f"{etype}:{eid}"
        return {"id": mid, "etype": etype, "eid": eid, "label": label or "—",
                "sub": sub, "weight": weight[mid], **extra}

    for p in s.execute(select(m.Person.id, m.Person.canonical_name, m.Person.aliases,
                              m.Person.notes)).all():
        planet = classify_person(roles=roles[p.id], notes=p.notes, aliases=p.aliases or (),
                                 domains=pdomains[p.id])
        sub = (roles[p.id][0] if roles[p.id] else None) or ((p.notes or "")[:60] or None)
        buckets[planet].append(member("person", p.id, p.canonical_name, sub))
    for pl in s.execute(select(m.Place.id, m.Place.name, m.Place.type)).all():
        buckets["places"].append(member("place", pl.id, pl.name, pl.type))
    for it in s.execute(select(m.Item.id, m.Item.name, m.Item.category)).all():
        buckets["items"].append(member("item", it.id, it.name, it.category))
    for oc in s.execute(select(m.Occasion.id, m.Occasion.name, m.Occasion.date)).all():
        buckets["occasions"].append(member("occasion", oc.id, oc.name, _date(oc.date)))

    collections = s.execute(select(m.Collection).order_by(m.Collection.created_at,
                                                          m.Collection.id)).scalars().all()
    coll_kinds = {c.kind_slug for c in collections}
    for r in records:
        if r.kind in coll_kinds:
            planet = f"collection:{r.kind}"
        elif r.kind == "event":
            planet = "occasions"
        elif r.domain == "job":
            planet = "work"
        else:
            planet = f"domain:{r.domain or 'other'}"
        when = r.occurred_at or r.due_at
        buckets[planet].append(member(
            "record", r.id, r.title, _title(r.kind).lower(),
            when=_date(when), status=r.status, detail=(r.body or "")[:280] or None,
        ))

    overrides = themes.overrides() if themes is not None else {}

    def theme(pid):
        return themes.resolved(pid, overrides) if themes is not None else default_theme(pid)

    planets = []

    def add(pid, label, kind, synonyms, keep_empty=False):
        ms = buckets.get(pid, [])
        if not ms and not keep_empty:
            return
        ms.sort(key=lambda x: (-x["weight"], x["label"].lower(), x["id"]))
        planets.append({"id": pid, "label": label, "kind": kind, "synonyms": synonyms,
                        "count": len(ms), "members": ms[:member_cap], "theme": theme(pid)})

    for pid, label, kind, syn in CORE_PLANETS:
        add(pid, label, kind, syn, keep_empty=True)
    for c in collections:
        add(f"collection:{c.kind_slug}", c.name, "collection", list(c.synonyms or []))
    for pid in sorted(k for k in buckets if k.startswith("domain:")):
        slug = pid.split(":", 1)[1]
        add(pid, _title(slug), "domain", [slug.replace("_", " ")])

    shown = {mm["id"] for p in planets for mm in p["members"]}
    seen = set()
    out_edges = []
    for a, b in edges:
        if a in shown and b in shown and (a, b) not in seen:
            seen.add((a, b))
            out_edges.append([a, b])
            if len(out_edges) >= edge_cap:
                break
    return {"planets": planets, "edges": out_edges, "presets": list(PRESETS),
            "total": sum(p["count"] for p in planets)}


def planet_index(session) -> list[dict]:
    """Every planet that exists or could (id/label/synonyms only) — cheap,
    for the chat matcher; no members are loaded."""
    out = [{"id": pid, "label": label, "synonyms": syn} for pid, label, _, syn in CORE_PLANETS]
    for c in session.execute(select(m.Collection).order_by(m.Collection.created_at,
                                                           m.Collection.id)).scalars():
        out.append({"id": f"collection:{c.kind_slug}", "label": c.name,
                    "synonyms": list(c.synonyms or [])})
    doms = session.execute(select(m.Record.domain).distinct()).scalars().all()
    for d in sorted({d or "other" for d in doms} - {"job"}):
        out.append({"id": f"domain:{d}", "label": _title(d), "synonyms": [d.replace("_", " ")]})
    return out
