"""Names the user has told IO about, as the speech path needs them: the list
for fuzzy repair, the Whisper bias prompt, and the spell-out correction
(rename / merge / remember a mishearing). Deterministic; no model."""
from __future__ import annotations

import datetime as dt
import re
import threading
from dataclasses import dataclass

from sqlalchemy import func, select, text as sql

from io_assistant.db import models as m
from io_assistant.resolve.phonetic import COMMON, Known

__all__ = ["load_known", "bias_prompt", "NamesBias", "last_targets", "Target", "rename",
           "merge", "undo", "find_twin", "forget_alias", "BIAS_CHARS"]

BIAS_CHARS = 280        # ~70 tokens: Whisper's prompt window is 224, and long prompts slow decoding

_MODELS = {"person": (m.Person, "canonical_name"), "place": (m.Place, "name"),
           "item": (m.Item, "name")}


def _name(obj, kind):
    return getattr(obj, _MODELS[kind][1])


def load_known(session) -> list[Known]:
    out = []
    for kind, (model, col) in _MODELS.items():
        for r in session.execute(select(model.id, getattr(model, col), model.aliases)):
            if (r[1] or "").strip():
                out.append(Known(kind, r[0], r[1].strip(), tuple(r[2] or ())))
    return out


def bias_prompt(session, cap: int = BIAS_CHARS) -> str:
    """"Names: Al Ameer, Mehnaz, ..." from canonical names, newest-touched first,
    people before places before items, capped. Aliases are left out on purpose:
    a remembered mishearing would bias Whisper toward the wrong spelling."""
    rows = []
    for rank, (kind, (model, col)) in enumerate(_MODELS.items()):
        for n, ts in session.execute(select(getattr(model, col), model.updated_at)):
            rows.append((rank, ts, (n or "").strip()))
    rows.sort(key=lambda r: (r[0], -(r[1].timestamp() if r[1] else 0)))
    out, seen, size = [], set(), len("Names: .")
    for _, _, n in rows:
        if not n or n.lower() in seen or n.lower() in COMMON or len(n) > 40:
            continue
        if size + len(n) + 2 > cap:
            break
        seen.add(n.lower())
        out.append(n)
        size += len(n) + 2
    return f"Names: {', '.join(out)}." if out else ""


class NamesBias:
    """The prompt handed to Whisper, rebuilt only when an entity changed
    (cheap count + newest-update fingerprint per call)."""

    def __init__(self, session_factory):
        self._sf = session_factory
        self._key = None
        self._prompt = ""
        self._lock = threading.Lock()

    def prompt(self) -> str:
        try:
            with self._lock:
                s = self._sf()
                try:
                    key = tuple(s.execute(sql(
                        "SELECT (SELECT count(*)||max(updated_at)::text FROM people),"
                        "(SELECT count(*)||max(updated_at)::text FROM places),"
                        "(SELECT count(*)||max(updated_at)::text FROM items)")).one())
                    if key != self._key:
                        self._prompt, self._key = bias_prompt(s), key
                    return self._prompt
                finally:
                    s.close()
        except Exception:  # noqa: BLE001 - biasing is a nicety; never break transcription
            return ""


@dataclass(frozen=True)
class Target:
    kind: str
    id: int
    name: str
    new: bool = False          # created by the previous turn and used by nothing else


_LINKS = {"person": (m.RecordPerson, "person_id"), "place": (m.RecordPlace, "place_id")}


person_has_faces = None    # set by orchestrator.py: only the faces modules may read face tables


def _person_in_use(session, pid: int) -> bool:
    """Occasions or a named face cluster point at this person."""
    return bool(session.scalar(select(func.count()).select_from(m.OccasionPerson).where(
        m.OccasionPerson.person_id == pid))) or bool(person_has_faces and person_has_faces(session, pid))


def _is_new(session, kind: str, eid: int, utt_id: int) -> bool:
    """An entity the previous turn created: no record from any other utterance
    points at it, and (people) no occasion or face cluster either."""
    link, col = _LINKS[kind]
    if session.scalar(select(func.count()).select_from(link).join(
            m.Record, m.Record.id == link.record_id).where(
            getattr(link, col) == eid, m.Record.source_utterance_id != utt_id)):
        return False
    return not (kind == "person" and _person_in_use(session, eid))


def last_targets(session, now: dt.datetime, within_s: int = 1800) -> list[Target]:
    """People / places the previous turn's records are linked to. Only those
    marked ``new`` may be renamed by a spell-out."""
    last = session.execute(
        select(m.Utterance).where(m.Utterance.marker.is_distinct_from("namefix"))
        .order_by(m.Utterance.id.desc()).limit(1)).scalar_one_or_none()
    if last is None or abs((now - last.captured_at).total_seconds()) > within_s:
        return []
    ids = select(m.Record.id).where(m.Record.source_utterance_id == last.id)
    out = []
    for kind, (link, col) in _LINKS.items():
        model = _MODELS[kind][0]
        for (eid,) in session.execute(select(getattr(link, col)).where(
                link.record_id.in_(ids)).distinct()).all():
            ent = session.get(model, eid)
            if ent is not None:
                out.append(Target(kind, eid, _name(ent, kind), _is_new(session, kind, eid, last.id)))
    return out


def find_twin(session, kind: str, name: str, not_id: int):
    model, col = _MODELS[kind]
    return session.execute(select(model).where(
        func.lower(getattr(model, col)) == name.lower(), model.id != not_id)).scalars().first()


def _swap(s: str | None, old: str, new: str) -> str | None:
    return re.sub(re.escape(old), lambda _: new, s, flags=re.I) if s else s


def _records(session, kind: str, eid: int) -> list[m.Record]:
    link, col = _LINKS[kind]
    return [r for (r,) in session.execute(
        select(m.Record).join(link, link.record_id == m.Record.id).where(getattr(link, col) == eid))]


def rename(session, t: Target, new_name: str) -> dict:
    """Rename a NEW entity in place, rewrite its records' text, remember the old
    form as an alias. Returns an undo snapshot (JSON-able) with the exact old values."""
    model, col = _MODELS[t.kind]
    ent = session.get(model, t.id)
    old = _name(ent, t.kind)
    snap = {"op": "rename", "kind": t.kind, "id": t.id, "old": old, "new": new_name,
            "aliases": list(ent.aliases or []), "remembered": None,
            "records": [[r.id, r.title, r.body] for r in _records(session, t.kind, t.id)]}
    setattr(ent, col, new_name)
    if old.lower() != new_name.lower() and not all(
            w in COMMON for w in re.findall(r"[a-z]+", old.lower())):
        if old.lower() not in {a.lower() for a in ent.aliases or []}:
            ent.aliases = [*(ent.aliases or []), old]
        snap["remembered"] = old
    for rid, title, body in snap["records"]:
        rec = session.get(m.Record, rid)
        rec.title, rec.body = _swap(title, old, new_name), _swap(body, old, new_name)
    session.flush()
    return snap


def merge(session, t: Target, twin_id: int) -> dict | None:
    """Point the new entity's records at the existing ``twin`` and drop the now
    empty row. None when it would lose something (people with occasions / faces)."""
    if t.kind == "person" and _person_in_use(session, t.id):
        return None
    model, col = _MODELS[t.kind]
    link, lcol = _LINKS[t.kind]
    ent, twin = session.get(model, t.id), session.get(model, twin_id)
    moved = [r.id for r in _records(session, t.kind, t.id)]
    had = {r for (r,) in session.execute(select(link.record_id).where(getattr(link, lcol) == twin_id))}
    snap = {"op": "merge", "kind": t.kind, "old": _name(ent, t.kind), "aliases": list(ent.aliases or []),
            "moved": moved, "twin": twin_id, "twin_had": sorted(had & set(moved)),
            "twin_aliases": list(twin.aliases or []), "twin_name": _name(twin, t.kind),
            "records": [[r.id, r.title, r.body] for r in _records(session, t.kind, t.id)]}
    new = _name(twin, t.kind)
    for rid in moved:
        if rid not in had:
            session.add(link(**{"record_id": rid, lcol: twin_id}))
        rec = session.get(m.Record, rid)
        rec.title, rec.body = _swap(rec.title, snap["old"], new), _swap(rec.body, snap["old"], new)
    old = snap["old"]
    als = [*(twin.aliases or []), *(ent.aliases or [])]
    if not all(w in COMMON for w in re.findall(r"[a-z]+", old.lower())):
        als.append(old)
        snap["remembered"] = old
    twin.aliases = list(dict.fromkeys(a for a in als if a.lower() != new.lower()))
    session.flush()
    session.delete(ent)
    session.flush()
    return snap


def undo(session, snap: dict) -> str:
    """Put things back exactly as the snapshot recorded them. A message."""
    model, col = _MODELS[snap["kind"]]
    if snap["op"] == "rename":
        ent = session.get(model, snap["id"])
        if ent is None:
            return "I can't undo that: the name was changed or removed since."
        setattr(ent, col, snap["old"])
        ent.aliases = list(snap["aliases"])
        for rid, title, body in snap["records"]:
            rec = session.get(m.Record, rid)
            if rec is not None:
                rec.title, rec.body = title, body
        session.flush()
        return f'Put back: "{snap["new"]}" is "{snap["old"]}" again.'
    link, lcol = _LINKS[snap["kind"]]
    twin = session.get(model, snap["twin"])
    if twin is None:
        return "I can't undo that: the name was changed or removed since."
    ent = model(**{col: snap["old"], "aliases": list(snap["aliases"])})
    session.add(ent)
    session.flush()
    for rid in snap["moved"]:
        if rid not in snap["twin_had"]:
            session.execute(link.__table__.delete().where(
                link.record_id == rid, getattr(link, lcol) == snap["twin"]))
        session.add(link(**{"record_id": rid, lcol: ent.id}))
    for rid, title, body in snap["records"]:
        rec = session.get(m.Record, rid)
        if rec is not None:
            rec.title, rec.body = title, body
    twin.aliases = list(snap["twin_aliases"])
    session.flush()
    return f'Put back: "{snap["old"]}" is its own entry again, separate from {snap["twin_name"]}.'


def forget_alias(session, kind: str, eid: int, alias: str) -> bool:
    ent = session.get(_MODELS[kind][0], eid)
    if ent is None:
        return False
    kept = [a for a in (ent.aliases or []) if a.lower() != alias.lower()]
    if len(kept) == len(ent.aliases or []):
        return False
    ent.aliases = kept
    session.flush()
    return True
