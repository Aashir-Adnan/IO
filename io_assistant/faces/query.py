"""Chat questions about people in photos — answered from face data only.

"show me photos of Areeba", "how many photos do I have of Dan", "when was the
last photo of Maya". Fully deterministic: regexes recognise the three shapes,
`people` names/aliases resolve to *named* face groups (never an unnamed one —
IO never guesses who someone is), and the photos are SQL over `faces`,
restricted to the opted-in folders. No model call."""
from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import func, select

from io_assistant.db import models as m
from io_assistant.faces import store

__all__ = ["parse", "face_people", "resolve", "photo_nodes", "FaceQuery", "answer"]

_NOUN = r"(?:photos?|pictures?|pics?|images?|selfies)"
_OF = r"(?:of|with|featuring|including)"
_COUNT = re.compile(
    rf"\bhow many\s+{_NOUN}\b.*?\b{_OF}\s+(?P<who>.+?)\s*[?.!]*\s*$", re.I)
_LAST = re.compile(
    rf"\b(?:when\b.*?\b(?:last|latest|most recent|newest)\b.*?{_NOUN}|"
    rf"(?:last|latest|most recent|newest)\s+{_NOUN})\s+{_OF}\s+(?P<who>.+?)\s*[?.!]*\s*$", re.I)
_LAST2 = re.compile(
    rf"\bwhen\s+did\s+i\s+last\s+(?:take|get|have)\s+(?:a\s+)?{_NOUN}\s+{_OF}\s+(?P<who>.+?)\s*[?.!]*\s*$", re.I)
_SHOW = re.compile(
    rf"^\s*(?:(?:please\s+)?(?:can you\s+)?(?:show|find|get|pull up|bring up|open|display|see|list)"
    rf"(?:\s+me)?(?:\s+all)?(?:\s+(?:the|my|of))?\s+)?(?:all\s+)?(?:the\s+|my\s+)?(?:\w+\s+)?{_NOUN}\s+{_OF}\s+"
    rf"(?P<who>.+?)\s*[?.!]*\s*$", re.I)
_SPLIT = re.compile(r"\s*(?:,|\band\b|&)\s*", re.I)


@dataclass
class FaceQuery:
    mode: str                 # "show" | "count" | "last"
    who: list[str]


def parse(text: str) -> FaceQuery | None:
    t = (text or "").strip()
    if not t or len(t) > 160:
        return None
    for rx, mode in ((_COUNT, "count"), (_LAST, "last"), (_LAST2, "last"), (_SHOW, "show")):
        mt = rx.search(t)
        if mt:
            who = [w.strip(" '\"") for w in _SPLIT.split(mt.group("who")) if w.strip(" '\"")]
            who = [re.sub(r"^(?:my\s+|the\s+)", "", w, flags=re.I) for w in who]
            if who and len(who) <= 4:
                return FaceQuery(mode, who)
    return None


def face_people(session) -> list[m.Person]:
    """People who have a named, visible group in an opted-in folder."""
    if not store.active_roots(session):
        return []
    return list(session.execute(
        select(m.Person).join(m.FaceCluster, m.FaceCluster.person_id == m.Person.id)
        .where(~m.FaceCluster.hidden, m.FaceCluster.n_faces > 0)
        .group_by(m.Person.id).order_by(m.Person.id)).scalars())


def resolve(session, name: str) -> tuple[str, list[m.Person]]:
    """("one"|"ask"|"none", people) among face people. Exact name/alias first,
    then a unique first/last-word match; more than one ⇒ ask."""
    n = re.sub(r"\s+", " ", name.strip()).casefold()
    people = face_people(session)

    def names(p):
        return {re.sub(r"\s+", " ", x.strip()).casefold() for x in [p.canonical_name, *(p.aliases or [])]}

    exact = [p for p in people if n in names(p)]
    if len(exact) == 1:
        return "one", exact
    if exact:
        return "ask", exact
    words = n.split()
    part = [p for p in people
            if any((w := x.split()) and len(w) > len(words) and (w[:len(words)] == words or w[-len(words):] == words)
                   for x in names(p))]
    if len(part) == 1:
        return "one", part
    return ("ask", part) if part else ("none", [])


def photo_nodes(session, person_ids: list[int], limit: int = 200) -> list[m.FileNode]:
    """Photos that contain every one of the people, newest first, only inside
    the opted-in folders."""
    roots = store.active_roots(session)
    if not roots or not person_ids:
        return []
    ids = [r[0] for r in session.execute(
        select(m.Face.file_id)
        .join(m.FaceCluster, m.FaceCluster.id == m.Face.cluster_id)
        .where(m.FaceCluster.person_id.in_(person_ids), ~m.FaceCluster.hidden)
        .group_by(m.Face.file_id)
        .having(func.count(func.distinct(m.FaceCluster.person_id)) == len(set(person_ids)))).all()]
    if not ids:
        return []
    when = func.coalesce(m.FileNode.captured_at, m.FileNode.mtime, m.FileNode.created_at)
    nodes = session.execute(select(m.FileNode).where(m.FileNode.id.in_(ids))
                            .order_by(when.desc(), m.FileNode.id.desc())).scalars().all()
    nodes = [n for n in nodes if any(store.under(n.path_key, r) for r in roots)]
    return nodes[:limit] if limit else nodes


def when_of(n: m.FileNode):
    return n.captured_at or n.mtime or n.created_at


@dataclass
class Answer:
    text: str
    nodes: list[m.FileNode]
    label: str = ""


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def answer(session, q: FaceQuery) -> Answer | None:
    """None ⇒ not about people IO has named: fall through to the normal paths."""
    chosen: list[m.Person] = []
    for w in q.who:
        kind, ppl = resolve(session, w)
        if kind == "none":
            return None
        if kind == "ask":
            opts = " or ".join(p.canonical_name for p in ppl)
            return Answer(f"Which {w} do you mean — {opts}?", [])
        chosen.append(ppl[0])
    names = [p.canonical_name for p in chosen]
    nodes = photo_nodes(session, [p.id for p in chosen])
    who = _join(names)
    if not nodes:
        return Answer(f"I don't have any photos with {who} in them yet.", [], who)
    n = len(nodes)
    if q.mode == "count":
        return Answer(f"You have {n} photo{'' if n == 1 else 's'} with {who} in {'it' if n == 1 else 'them'}.",
                      nodes, who)
    if q.mode == "last":
        newest = nodes[0]
        d = when_of(newest)
        day = f"{d.day} {d.strftime('%B %Y')}" if d else "an unknown date"
        return Answer(f"The most recent photo with {who} is from {day}.", [newest], who)
    return Answer(f"{n} photo{'' if n == 1 else 's'} with {who}", nodes, who)
