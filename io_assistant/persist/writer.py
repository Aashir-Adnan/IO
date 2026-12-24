from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import func, select

from io_assistant.backend.embed import embed_or_none
from io_assistant.db import models as m
from io_assistant.models_domain import (
    ExtractionResult,
    normalize_domain,
    normalize_kind,
)
from io_assistant.resolve.dates import (
    DateResult,
    ground,
    is_past_tense,
    is_someday_phrase,
    recover_phrase,
    recover_recurrence,
    start_of_day,
    to_rrule,
)

__all__ = ["PersistError", "PersistResult", "persist_store"]

_STATUS_KINDS = {"task", "chore"}


def _is_someday(rec) -> bool:
    """A bare task whose date phrasing says 'no rush' / 'someday' — keep it
    dateless instead of defaulting it to due-today."""
    # an event-triggered reminder ("next time I go grocery shopping") has no date
    return (is_someday_phrase(rec.when_phrase) or is_someday_phrase(rec.due_phrase)
            or bool((rec.attributes or {}).get("trigger")))


_SPAN_PRECISIONS = {"week", "month", "year"}
_CLOSED = {"done", "dropped"}


@dataclass
class _Dates:
    when_phrase: str | None
    due_phrase: str | None
    when: DateResult
    due: DateResult
    undated: bool = False     # a date was said but couldn't be grounded: no due-today default


def _record_dates(rec, utterance: str, now: datetime, *, past: bool,
                  single: bool) -> _Dates:
    """Ground a record's dates deterministically (rules/llm-boundaries.md):
    recover a day/time/range end the model dropped from the utterance, read a
    bare weekday in a past-tense sentence as the last one, and treat a future
    `when` on an open task as its due date."""
    when_p, due_p = rec.when_phrase, rec.due_phrase
    kind = normalize_kind(rec.kind)
    todo = kind in _STATUS_KINDS and rec.status not in _CLOSED
    # a repeat the model left in a date slot ("each day") or dropped ("yearly on
    # March 3rd") is a recurrence, not a date to ground
    if not rec.recurrence_phrase and not is_past_tense(utterance):
        slot = next((p for p in (rec.when_phrase, rec.due_phrase) if p and to_rrule(p)), None)
        said = recover_recurrence(utterance)
        # the utterance's fuller rule wins over the slot's piece ("Wednesdays" of "Wednesdays and Sundays")
        if slot and said and slot.lower() in said.lower():
            slot = said
        rec.recurrence_phrase = slot or (said if todo else None)
    # "on the last day of the month" is a date, not a repeat, when nothing says "every"
    if rec.recurrence_phrase and not to_rrule(rec.recurrence_phrase):
        g = ground(rec.recurrence_phrase, now)
        if g.ok and g.value is not None and not (rec.when_phrase or rec.due_phrase):
            rec.when_phrase, rec.recurrence_phrase = rec.recurrence_phrase, None
    if rec.recurrence_phrase:
        if to_rrule(rec.when_phrase):
            rec.when_phrase = None
        if to_rrule(rec.due_phrase):
            rec.due_phrase = None
    when_p, due_p = rec.when_phrase, rec.due_phrase
    if not _is_someday(rec):
        if when_p is None and due_p is None:
            if single and not rec.recurrence_phrase:
                found = recover_phrase(utterance, None)
                if found and todo and not past:
                    due_p = found
                elif found:
                    when_p = found
        else:
            when_p = recover_phrase(utterance, when_p) if when_p else when_p
            due_p = recover_phrase(utterance, due_p) if due_p else due_p
    when = ground(when_p, now, past=past)
    due = ground(due_p, now)
    if (todo and not past and due_p is None and when.value is not None
            and when.value >= start_of_day(now)):
        due, when = when, DateResult(None, True)
        due_p, when_p = when_p, None
    return _Dates(when_p, due_p, when, due)


class PersistError(Exception):
    pass


@dataclass
class PersistResult:
    utterance_id: int
    record_ids: list[int] = field(default_factory=list)
    new_entities: list[tuple[str, str]] = field(default_factory=list)
    gated: bool = False
    gate_reasons: list[str] = field(default_factory=list)
    # (table, id) of every row this call created — provenance for imports
    created: list[tuple[str, int]] = field(default_factory=list)
    # date / repeat phrases that could not be grounded: the rows were stored
    # without them (and the ack says so) instead of gating a clear task
    undated: list[str] = field(default_factory=list)


_ENTITY_LISTS = (
    ("person", "people"),
    ("place", "places"),
    ("item", "items"),
)


def persist_store(
    session,
    embedder,
    resolver,
    *,
    utterance_text: str,
    source: str,
    captured_at: datetime,
    extraction: ExtractionResult,
    now: datetime,
    confidence_gate: float,
    confirmed: bool = False,
    existing_utterance_id: int | None = None,
) -> PersistResult:
    # 1. Utterance row — always kept. On a confirm-replay we reuse the
    #    utterance recorded by the gated first pass instead of inserting one.
    if existing_utterance_id is not None:
        utt = session.get(m.Utterance, existing_utterance_id)
        if utt is None:
            raise PersistError(
                f"utterance {existing_utterance_id} no longer exists"
            )
        utterance_id = utt.id
    else:
        utt = m.Utterance(
            text=utterance_text,
            source=source,
            captured_at=captured_at,
            resolved_intent="store",
        )
        session.add(utt)
        session.flush()
        utterance_id = utt.id

    # 2. Resolve pass (read-only). Deduped by (etype, lowered name) so a name
    #    repeated inside one extraction is resolved — and later created — once.
    outcomes: dict[tuple[str, str], object] = {}
    entity_names: dict[tuple[str, str], str] = {}
    entity_aliases: dict[tuple[str, str], list[str]] = {}
    for etype, attr in _ENTITY_LISTS:
        for ent in getattr(extraction, attr):
            key = (etype, ent.name.lower())
            if key in outcomes:
                for alias in ent.aliases:
                    if alias not in entity_aliases[key]:
                        entity_aliases[key].append(alias)
                continue
            entity_names[key] = ent.name
            entity_aliases[key] = list(ent.aliases)
            outcomes[key] = resolver.resolve(etype, ent.name, list(ent.aliases))

    # 3. Gate check.
    gate_reasons: list[str] = []
    undated: list[str] = []
    for (etype, _lname), outcome in outcomes.items():
        if getattr(outcome, "ambiguous", False):
            name = entity_names[(etype, _lname)]
            gate_reasons.append(
                f"ambiguous {etype} '{name}' — did you mean "
                f"'{outcome.candidate_name}'?"
            )

    past = is_past_tense(utterance_text)
    single = len(extraction.records) == 1
    dates = [_record_dates(rec, utterance_text, now, past=past, single=single)
             for rec in extraction.records]
    for rec, d in zip(extraction.records, dates):
        if rec.confidence < confidence_gate:
            gate_reasons.append(
                f"low confidence ({rec.confidence}) on '{rec.title}'"
            )
        # A clear task whose date words don't ground ("when I leave the office",
        # "after lunch") is stored undated and the ack says so; never a gate.
        if d.when_phrase and not d.when.ok:
            undated.append(d.when_phrase)
            d.when_phrase, d.when, d.undated = None, DateResult(None, True), True
        if d.due_phrase and not d.due.ok:
            undated.append(d.due_phrase)
            d.due_phrase, d.due, d.undated = None, DateResult(None, True), True
        if rec.recurrence_phrase and to_rrule(rec.recurrence_phrase) is None:
            undated.append(rec.recurrence_phrase)
            rec.recurrence_phrase = None

    for occ in extraction.occasions:
        if occ.date_phrase and not ground(occ.date_phrase, now).ok:
            undated.append(occ.date_phrase)

    if gate_reasons and not confirmed:
        return PersistResult(
            utterance_id=utterance_id,
            record_ids=[],
            new_entities=[],
            gated=True,
            gate_reasons=gate_reasons,
        )

    # 4. Write pass — inside a SAVEPOINT so a failure rolls back only the
    #    write-pass rows, leaving the already-flushed utterance row intact.
    try:
        with session.begin_nested():
            res = _write(
                session,
                embedder,
                resolver,
                extraction,
                now,
                confirmed,
                utterance_id,
                outcomes,
                entity_names,
                entity_aliases,
                dates,
            )
            res.undated = list(dict.fromkeys(undated))
            return res
    except PersistError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise PersistError(str(exc)) from exc


def _write(
    session,
    embedder,
    resolver,
    extraction: ExtractionResult,
    now: datetime,
    confirmed: bool,
    utterance_id: int,
    outcomes: dict,
    entity_names: dict,
    entity_aliases: dict,
    dates: list[_Dates],
) -> PersistResult:
    new_entities: list[tuple[str, str]] = []
    created: list[tuple[str, int]] = []
    entity_ids: dict[tuple[str, str], int] = {}
    _table = {"person": "people", "place": "places", "item": "items"}

    # `outcomes` is already deduped by (etype, lowered name), so each unique
    # entity is created at most once and every later reference reuses the id.
    for key, outcome in outcomes.items():
        etype, _lname = key
        name = entity_names[key]
        if outcome.entity_id is not None:
            entity_ids[key] = outcome.entity_id
        elif getattr(outcome, "ambiguous", False):
            # Confirmed past an ambiguity gate means "yes, that candidate" —
            # accept the suggestion rather than creating the duplicate the
            # gate exists to prevent.
            entity_ids[key] = outcome.candidate_id
        else:
            entity_ids[key] = resolver.create(
                etype, name, list(entity_aliases[key])
            )
            new_entities.append((etype, name))
            created.append((_table[etype], entity_ids[key]))

    def _ensure(etype: str, raw_name: str) -> int | None:
        """Resolve/create an entity referenced only inside a record (not in the
        top-level people/places/items lists), so its link is not dropped."""
        if not raw_name:
            return None
        key = (etype, raw_name.lower())
        if key in entity_ids:
            return entity_ids[key]
        outcome = resolver.resolve(etype, raw_name, [])
        if outcome.entity_id is not None:
            entity_ids[key] = outcome.entity_id
        elif getattr(outcome, "ambiguous", False):
            entity_ids[key] = outcome.candidate_id
        else:
            entity_ids[key] = resolver.create(etype, raw_name, [])
            new_entities.append((etype, raw_name))
            created.append((_table[etype], entity_ids[key]))
        return entity_ids[key]

    # Occasions: dedupe by case-insensitive name.
    occasion_ids: dict[str, int] = {}
    for occ in extraction.occasions:
        existing = session.execute(
            select(m.Occasion).where(
                func.lower(m.Occasion.name) == occ.name.lower()
            )
        ).scalars().first()
        if existing is not None:
            occasion_ids[occ.name.lower()] = existing.id
            continue
        dr = ground(occ.date_phrase, now)
        obj = m.Occasion(
            name=occ.name,
            date=dr.value.date() if dr.value is not None else None,
        )
        obj.embedding = embed_or_none(embedder, occ.name)
        session.add(obj)
        session.flush()
        occasion_ids[occ.name.lower()] = obj.id
        created.append(("occasions", obj.id))

    from io_assistant.collections.registry import (
        checkable_kinds as _checkable_kinds,
        upsert_collection,
    )

    record_ids: list[int] = []
    for rec, d in zip(extraction.records, dates):
        kind = normalize_kind(rec.kind)
        checkable = (
            kind in _STATUS_KINDS
            or kind in _checkable_kinds(session)
            or (rec.collection is not None and rec.collection.checkable)
        )
        status = "open" if checkable and rec.status is None else rec.status
        assigned_by_id = None
        if rec.assigned_by:
            assigned_by_id = _ensure("person", rec.assigned_by)

        occurred = d.when.value
        due = d.due.value
        span = d.when if occurred is not None else d.due
        ends = span.end
        attributes = dict(rec.attributes or {})
        if span.precision in _SPAN_PRECISIONS:
            attributes["date_precision"] = span.precision
        # A bare "I need to X" task/chore — no when, no due, no recurrence, not
        # "someday" — defaults to due-today and rolls forward (read-time) until
        # it is closed. events/gym_session/etc are never touched.
        if (
            kind in _STATUS_KINDS
            and due is None
            and occurred is None
            and not rec.recurrence_phrase
            and not _is_someday(rec)
            and not d.undated
        ):
            due = start_of_day(now)

        row = m.Record(
            kind=kind,
            domain=normalize_domain(rec.domain),
            title=rec.title,
            body=rec.body,
            occurred_at=occurred,
            due_at=due,
            ends_at=ends,
            recurrence_rule=to_rrule(rec.recurrence_phrase),
            status=status,
            assigned_by_person_id=assigned_by_id,
            attributes=attributes,
            source_utterance_id=utterance_id,
        )
        row.embedding = embed_or_none(
            embedder, (rec.title + "\n" + (rec.body or "")).strip()
        )
        session.add(row)
        session.flush()
        record_ids.append(row.id)
        created.append(("records", row.id))

        if rec.collection is not None:
            upsert_collection(
                session,
                kind_slug=kind,
                proposal=rec.collection,
                example_record_id=row.id,
                now=now,
            )

        # Two names can resolve to one entity ("Detroit" / "Detroit area"):
        # link each entity once per record (the link tables' primary key).
        for names, etype, link, col in (
            (rec.people, "person", m.RecordPerson, "person_id"),
            (rec.places, "place", m.RecordPlace, "place_id"),
            (rec.items, "item", m.RecordItem, "item_id"),
        ):
            linked: set[int] = set()
            for name in names:
                eid = _ensure(etype, name)
                if eid is not None and eid not in linked:
                    linked.add(eid)
                    session.add(link(record_id=row.id, **{col: eid}))
        linked_occ: set[int] = set()
        for oname in rec.occasions:
            oid = occasion_ids.get(oname.lower())
            if oid is not None and oid not in linked_occ:
                linked_occ.add(oid)
                session.add(m.RecordOccasion(record_id=row.id, occasion_id=oid))
        session.flush()

    return PersistResult(
        utterance_id=utterance_id,
        record_ids=record_ids,
        new_entities=new_entities,
        gated=False,
        gate_reasons=[],
        created=created,
    )
