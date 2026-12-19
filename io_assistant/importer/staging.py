"""Import jobs: staging, preview, commit and undo. Deterministic throughout.

Only `run_batch` touches the model, through the existing `Backend.extract`
(the same prompt a chat "store" uses), with one retry on bad JSON, exactly like
`extract.extractor.Extractor`. Everything else is Python:
  - the preview resolves names with the existing EntityResolver (read-only);
  - sensitivity (health / finance), "old to-do" and low-confidence flags are
    rules, not model judgements;
  - dates are grounded against the time of the sentence they came from
    (`resolve.dates.ground`), never by the model;
  - commit writes through `persist.writer.persist_store`, and records every row
    it created in `import_rows`, so undo removes exactly those.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import exists, func, or_, select

from io_assistant.backend.interface import BackendParseError, ModelCallPreempted
from io_assistant.db import models as m
from io_assistant.extract.scrub import scrub_roles
from io_assistant.importer.batching import make_batches
from io_assistant.importer.names import find_candidates
from io_assistant.importer.parsers import Export
from io_assistant.importer.prefilter import reduce_export
from io_assistant.models_domain import ExtractionResult, normalize_domain, normalize_kind
from io_assistant.persist.writer import persist_store
from io_assistant.resolve.dates import ground

__all__ = [
    "BackendUnavailable", "commit_job", "create_job", "ground_to_lines", "is_sensitive",
    "verbatim_facts",
    "job_summary",
    "next_pending_batch", "preview", "run_batch", "undo_job",
]

ACTIVE = ("running", "paused")
_TODO_KINDS = {"task", "chore"}
_SENSITIVE = re.compile(
    r"\b(?:diagnos\w*|medicat\w*|medicine|prescri\w*|therap\w*|depress\w*|anxiety|"
    r"adhd|autis\w*|bipolar|cancer|diabet\w*|asthma|illness|disease|disorder|"
    r"symptom\w*|surgery|pregnan\w*|miscarr\w*|hospital\w*|mental health|"
    r"allerg\w*|blood pressure|cholesterol|weight|bmi|"
    r"salary|income|wage|debt|loan|mortgage|rent|savings|bank\w*|credit card|"
    r"tax\w*|invest\w*|stocks?|crypto\w*|bitcoin|net worth|pension|bankrupt\w*|"
    r"insurance)\b",
    re.IGNORECASE,
)


class BackendUnavailable(Exception):
    """The model backend could not be reached: the job pauses, nothing is lost."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _at(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


# --- create ------------------------------------------------------------------------

def create_job(session, exp: Export, filename: str) -> m.ImportJob:
    red = reduce_export(exp)
    batches = make_batches(red.candidates)
    stats = dict(red.stats)
    stats["batches"] = len(batches)
    job = m.ImportJob(
        service=exp.service, filename=filename[:200], stats=stats,
        status="running" if batches else "ready",
        total_batches=len(batches), done_batches=0, model_calls=0,
    )
    session.add(job)
    session.flush()
    for i, b in enumerate(batches):
        session.add(m.ImportBatch(
            job_id=job.id, seq=i, status="pending",
            lines=[{"text": c.text, "at": c.at.isoformat() if c.at else None,
                    "section": c.conversation} for c in b.lines],
        ))
    session.flush()
    return job


def _batch_text(batch: m.ImportBatch) -> str:
    return "\n".join(f"- {ln['text']}" for ln in batch.lines)


def _batch_now(batch: m.ImportBatch, fallback: datetime) -> datetime:
    times = [t for t in (_at(ln.get("at")) for ln in batch.lines) if t is not None]
    return max(times) if times else fallback


# --- extract (the only model call) --------------------------------------------------

def next_pending_batch(session, job_id: int) -> m.ImportBatch | None:
    return session.execute(
        select(m.ImportBatch)
        .where(m.ImportBatch.job_id == job_id, m.ImportBatch.status == "pending")
        .order_by(m.ImportBatch.seq).limit(1)
    ).scalars().first()


_LABEL_GROUP = {"person": "people", "place": "places", "thing": "items"}


def labels_to_extraction(labels: dict[str, str]) -> dict:
    """The model's labels as an extraction dump. Organisations and "other"
    are dropped: IO has no table for them, and the facts keep their words."""
    out: dict = {"people": [], "places": [], "items": [], "occasions": [], "records": []}
    for name, label in labels.items():
        if label in _LABEL_GROUP:
            out[_LABEL_GROUP[label]].append({"name": name, "aliases": [], "confidence": 1.0})
    return out


_KNOWN = (("person", m.Person, m.Person.canonical_name), ("place", m.Place, m.Place.name),
          ("item", m.Item, m.Item.name))
_KNOWN_LABEL = {"person": "person", "place": "place", "item": "thing"}


def known_labels(session, names: list[str]) -> dict[str, str]:
    """Names IO already has, by exact name or alias (any case), with their
    type. These never go to the model: the same name always gets the same
    type, whatever the model would say this time."""
    low = {n.lower(): n for n in names}
    out: dict[str, str] = {}
    if not low:
        return out
    for etype, model, col in _KNOWN:
        rows = session.execute(select(col, model.aliases)).all()
        for name, aliases in rows:
            for k in [name, *(aliases or [])]:
                if k and k.lower() in low and low[k.lower()] not in out:
                    out[low[k.lower()]] = _KNOWN_LABEL[etype]
    return out


def batch_names(session, job: m.ImportJob, batch: m.ImportBatch
                ) -> tuple[list[str], dict[str, str]] | None:
    """For a pasted summary: (names for the model to label, names already
    known with their label). None for a chat export, which still goes
    through the extract prompt."""
    if job.service != "paste":
        return None
    names = find_candidates(batch.lines)
    known = known_labels(session, names)
    return [n for n in names if n not in known], known


def extract_batch(backend, text: str, now: datetime, *,
                  names: tuple[list[str], dict[str, str]] | None = None
                  ) -> tuple[dict | None, int, str | None]:
    """(extraction dump or None, model calls made, error). One call, plus one
    retry on unparseable JSON. With `names` (a pasted summary) the call only
    labels those names. A backend that can't be reached raises
    BackendUnavailable so the job pauses instead of losing the batch."""
    calls = 0
    for attempt in (1, 2):
        calls += 1
        try:
            if names is not None:
                ask, known = names
                labels = backend.label_names(ask, text) if ask else {}
                if not ask:
                    calls -= 1                    # nothing new: no model call
                return labels_to_extraction({**labels, **known}), calls, None
            res = scrub_roles(backend.extract(text, now, context=None))
            return res.model_dump(mode="json"), calls, None
        except BackendParseError as e:
            if attempt == 2:
                return None, calls, f"unreadable model output: {e}"[:300]
        except ModelCallPreempted:
            raise                                 # a chat turn: retried later
        except Exception as e:  # noqa: BLE001 — network / Ollama down
            raise BackendUnavailable(str(e)[:300]) from e
    return None, calls, "unreachable"


def run_batch(session, backend, job: m.ImportJob, batch: m.ImportBatch) -> None:
    """Extract one batch and store the result in the staging area."""
    dump, calls, err = extract_batch(
        backend, _batch_text(batch), _batch_now(batch, job.created_at or _utc_now()),
        names=batch_names(session, job, batch))
    record_batch(session, job, batch, dump, calls, err)


def record_batch(session, job, batch, dump, calls, err) -> None:
    if dump is not None:
        dump = ground_to_lines(dump, batch.lines)
        if job.service == "paste":
            dump = verbatim_facts(dump, batch.lines)
    batch.extraction = dump
    batch.status = "done" if dump is not None else "failed"
    batch.error = err
    job.done_batches = (job.done_batches or 0) + 1
    job.model_calls = (job.model_calls or 0) + calls
    if job.done_batches >= job.total_batches and job.status == "running":
        job.status = "ready"
    session.flush()


# --- pasted summaries: the lines ARE the facts ----------------------------------------

_SECTION_DOMAINS = (
    ("social", r"people|family|friend|relationship"),
    ("learning", r"educat|school|stud|universit|course|learn"),
    ("job", r"work|job|career|employ|project|stack|skill|tech"),
    ("health", r"health|fitness"),
    ("finance", r"financ|money"),
    ("home", r"home|live|hardware|setup|house"),
)
_ORG = re.compile(r"\b(?:solutions|technologies|technology|inc|llc|ltd|corp|corporation|"
                  r"company|labs|systems|group|university|bank)\b\.?$", re.IGNORECASE)
_OCCASION = re.compile(r"birthday|anniversary|wedding|graduation|memorial|\bday\b", re.IGNORECASE)
_MY_NAME = re.compile(r"\bmy name is ([^.,;]+)", re.IGNORECASE)


def _flat(name: str) -> str:
    """"Aashir-Adnan" / "aashir_adnan" / "Aashir Adnan" -> "aashir adnan"."""
    return " ".join(re.sub(r"[-_.]+", " ", name).lower().split())


def section_domain(section: str | None) -> str:
    s = (section or "").lower()
    for domain, pat in _SECTION_DOMAINS:
        if re.search(pat, s):
            return domain
    return "other"


def _names_in(line: str, names: list[str]) -> list[str]:
    low = line.lower()
    out = []
    for n in names:
        if re.search(r"(?<![\w])" + re.escape(n.lower()) + r"(?![\w])", low):
            out.append(n)
    return out


def verbatim_facts(ext: dict, lines: list[dict]) -> dict:
    """A pasted summary is already one first-person fact per line, so each
    line becomes a `fact` record word for word, domain from its section
    heading. The model's own records are discarded (a small model rewrites
    past facts as to-dos); only its names are used, and only these:
    people who aren't the user (from "My name is ...") and aren't
    organisations, things with a proper name (a capital or digit), and
    occasions that are real dates (birthday, anniversary, ...). Each fact
    links to the names it literally contains."""
    me = {_flat(m.group(1)) for ln in lines for m in [_MY_NAME.search(ln["text"])] if m}
    people = [p for p in ext.get("people", []) or []
              if _flat(p.get("name") or "") not in me
              and not _ORG.search((p.get("name") or "").strip())]
    items = [i for i in ext.get("items", []) or [] if re.search(r"[A-Z0-9]", i.get("name") or "")]
    occasions = [o for o in ext.get("occasions", []) or [] if _OCCASION.search(o.get("name") or "")]
    places = list(ext.get("places", []) or [])
    # A model alias is an identity call ("Westland" aka "Canton" merges two
    # towns), and identity is the resolver's job: keep the names, drop aliases.
    people, places, items = ([{**e, "aliases": []} for e in group] for group in (people, places, items))
    pn = [p["name"] for p in people]
    pl = [p["name"] for p in places]
    it = [i["name"] for i in items]
    oc = [o["name"] for o in occasions]
    records = []
    for ln in lines:
        records.append({
            "kind": "fact", "domain": section_domain(ln.get("section")),
            "title": ln["text"], "confidence": 1.0, "attributes": {},
            "people": _names_in(ln["text"], pn), "places": _names_in(ln["text"], pl),
            "items": _names_in(ln["text"], it), "occasions": _names_in(ln["text"], oc),
        })
    return {"people": people, "places": places, "items": items,
            "occasions": occasions, "records": records}


# --- preview ----------------------------------------------------------------------

_ENTITY_GROUPS = (("person", "people"), ("place", "places"), ("item", "items"))
_WORD = re.compile(r"[a-z0-9]+")


def _words(s: str) -> set[str]:
    return {w for w in _WORD.findall((s or "").lower()) if len(w) > 2}


def _source_line(rec_text: str, lines: list[dict]) -> dict | None:
    """The batch line a record came from: the one sharing most words with its
    title/body/names. Deterministic; ties go to the earlier line."""
    want = _words(rec_text)
    best, score = None, 0
    for ln in lines:
        s = len(want & _words(ln["text"]))
        if s > score:
            best, score = ln, s
    return best


def _rec_text(rec: dict) -> str:
    return " ".join([rec.get("title") or "", rec.get("body") or "",
                     *rec.get("people", []), *rec.get("places", []), *rec.get("items", [])])


def is_sensitive(rec: dict) -> bool:
    """Finance is always sensitive. IO's `health` domain also holds fitness
    (gym sessions, cricket), so there a medical/money word decides."""
    if normalize_domain(rec.get("domain")) == "finance":
        return True
    return bool(_SENSITIVE.search(" ".join(
        [rec.get("kind") or "", rec.get("title") or "", rec.get("body") or ""])))


_SELF = {"me", "i", "myself", "user", "the user", "speaker", "the speaker", "you", "self"}


def _grounded(name: str, words: set[str], text: str) -> bool:
    n = (name or "").strip().lower()
    if not n:
        return False
    if n in text:
        return True
    return bool(_words(n) & words)


def ground_to_lines(ext: dict, lines: list[dict]) -> dict:
    """Hallucination guard, deterministic: keep only what the batch's own
    sentences support. An entity must share a word with them; a record
    must too (its title/body). The speaker ("me", "I") is never a person.
    Names dropped here are also taken out of every record's links."""
    text = "\n".join(ln["text"] for ln in lines).lower()
    words = _words(text)
    out = dict(ext)
    gone: set[tuple[str, str]] = set()
    for attr in ("people", "places", "items", "occasions"):
        kept = []
        for e in ext.get(attr, []) or []:
            name = e.get("name") or ""
            if (attr == "people" and name.strip().lower() in _SELF) or not _grounded(name, words, text):
                gone.add((attr, name.lower()))
                continue
            kept.append(e)
        out[attr] = kept
    recs = []
    for r in ext.get("records", []) or []:
        if not (_words((r.get("title") or "") + " " + (r.get("body") or "")) & words):
            continue
        r = dict(r)
        for attr in ("people", "places", "items", "occasions"):
            r[attr] = [n for n in r.get(attr, []) or []
                       if (attr, n.lower()) not in gone
                       and not (attr == "people" and n.strip().lower() in _SELF)
                       and _grounded(n, words, text)]
        if r.get("assigned_by") and (r["assigned_by"].strip().lower() in _SELF
                                     or not _grounded(r["assigned_by"], words, text)):
            r["assigned_by"] = None
        recs.append(r)
    out["records"] = recs
    return out


def _done_batches(session, job_id: int) -> list[m.ImportBatch]:
    return list(session.execute(
        select(m.ImportBatch)
        .where(m.ImportBatch.job_id == job_id, m.ImportBatch.status == "done")
        .order_by(m.ImportBatch.seq)
    ).scalars())


def preview(session, job: m.ImportJob, resolver, *, confidence_gate: float) -> dict:
    """What would be added, grouped, with the resolver's verdict per entity.
    Items carry a stable `key` the client sends back to exclude them."""
    groups: dict[str, list[dict]] = {"people": [], "places": [], "items": [],
                                     "occasions": [], "facts": []}
    seen: set[str] = set()
    for batch in _done_batches(session, job.id):
        ext = batch.extraction or {}
        for etype, attr in _ENTITY_GROUPS:
            names = [(e.get("name") or "").strip() for e in ext.get(attr, [])]
            names += [n.strip() for r in ext.get("records", []) for n in r.get(attr, [])]
            for name in names:
                key = f"{etype}:{name.lower()}"
                if not name or key in seen:
                    continue
                seen.add(key)
                out = resolver.resolve(etype, name, [])
                item = {"key": key, "name": name, "status": "new", "checked": True}
                if out.entity_id is not None:
                    item["status"] = "match"
                    item["match"] = _entity_name(session, etype, out.entity_id)
                elif out.ambiguous:
                    item["status"] = "maybe"
                    item["match"] = out.candidate_name
                groups[attr].append(item)
        for occ in ext.get("occasions", []):
            name = (occ.get("name") or "").strip()
            key = f"occasion:{name.lower()}"
            if not name or key in seen:
                continue
            seen.add(key)
            hit = session.execute(select(m.Occasion.id).where(
                func.lower(m.Occasion.name) == name.lower())).first()
            groups["occasions"].append({
                "key": key, "name": name, "date": occ.get("date_phrase"),
                "status": "match" if hit else "new", "checked": True})
        for i, rec in enumerate(ext.get("records", [])):
            src = _source_line(_rec_text(rec), batch.lines)
            sensitive = is_sensitive(rec)
            todo = normalize_kind(rec.get("kind") or "") in _TODO_KINDS
            low = float(rec.get("confidence") or 0) < confidence_gate
            reason = ("health or money" if sensitive else "old to-do" if todo
                      else "low confidence" if low else None)
            groups["facts"].append({
                "key": f"r{batch.seq}.{i}", "title": rec.get("title") or "",
                "kind": normalize_kind(rec.get("kind") or "note"),
                "domain": normalize_domain(rec.get("domain")),
                "source": src["text"] if src else None,
                "sensitive": sensitive, "reason": reason,
                "checked": reason is None,
            })
    p, pl = groups["people"], groups["places"]
    return {
        "job": job_summary(job),
        "groups": groups,
        "summary": {
            "people": len(p), "people_match": sum(x["status"] != "new" for x in p),
            "places": len(pl), "places_match": sum(x["status"] != "new" for x in pl),
            "items": len(groups["items"]), "occasions": len(groups["occasions"]),
            "facts": len(groups["facts"]),
            "sensitive": sum(f["sensitive"] for f in groups["facts"]),
        },
    }


def _entity_name(session, etype: str, eid: int) -> str | None:
    model, col = {"person": (m.Person, m.Person.canonical_name),
                  "place": (m.Place, m.Place.name),
                  "item": (m.Item, m.Item.name)}[etype]
    return session.execute(select(col).where(model.id == eid)).scalar()


# --- commit -----------------------------------------------------------------------

class _ImportResolver:
    """The resolver as an import uses it. A chat store asks before accepting a
    near-match; an import's commit can't, so it is stricter:
      - a vector-only lookalike is never merged (Canton is not Westland):
        it becomes a new entity;
      - an entity this same import created matches only by exact name or
        alias ("Discord" is not the "Discord bot" made two batches earlier).
    Exact and fuzzy matches to what IO already knew still merge, as the
    preview showed. Identity stays deterministic either way."""

    def __init__(self, inner):
        self._inner = inner
        self._mine: dict[tuple[str, int], set[str]] = {}

    def resolve(self, etype, name, aliases):
        from io_assistant.resolve.resolver import ResolveOutcome

        out = self._inner.resolve(etype, name, aliases)
        new = ResolveOutcome(None, True, False, None, None)
        if out.ambiguous:
            return new
        names = self._mine.get((etype, out.entity_id)) if out.entity_id is not None else None
        if names is not None and not ({name.lower(), *(a.lower() for a in aliases)} & names):
            return new
        return out

    def create(self, etype, name, aliases):
        eid = self._inner.create(etype, name, aliases)
        self._mine[(etype, eid)] = {name.lower(), *(a.lower() for a in aliases)}
        return eid

    def __getattr__(self, attr):
        return getattr(self._inner, attr)


def _filtered(ext: dict, seq: int, excluded: set[str], include_sensitive: bool,
              confidence_gate: float, picked: set[str] | None) -> ExtractionResult:
    """The batch's extraction minus everything the user unticked (and minus
    sensitive facts unless they opted in). Excluded names are taken out of
    the records too, so persist can't re-create them through a link."""
    gone = {k for k in excluded if ":" in k}
    keep_recs = []
    for i, rec in enumerate(ext.get("records", [])):
        key = f"r{seq}.{i}"
        if picked is not None:
            chosen = key in picked
        else:
            todo = normalize_kind(rec.get("kind") or "") in _TODO_KINDS
            low = float(rec.get("confidence") or 0) < confidence_gate
            chosen = not (todo or low)
        if key in excluded or not chosen:
            continue
        if is_sensitive(rec) and not include_sensitive:
            continue
        rec = dict(rec)
        rec["collection"] = None            # imports never touch the list registry
        for etype, attr in _ENTITY_GROUPS:
            rec[attr] = [n for n in rec.get(attr, []) if f"{etype}:{n.lower()}" not in gone]
        rec["occasions"] = [n for n in rec.get("occasions", [])
                            if f"occasion:{n.lower()}" not in gone]
        if rec.get("assigned_by") and f"person:{rec['assigned_by'].lower()}" in gone:
            rec["assigned_by"] = None
        keep_recs.append(rec)
    out = {"records": keep_recs}
    for etype, attr in _ENTITY_GROUPS:
        out[attr] = [e for e in ext.get(attr, [])
                     if f"{etype}:{(e.get('name') or '').lower()}" not in gone]
    out["occasions"] = [o for o in ext.get("occasions", [])
                        if f"occasion:{(o.get('name') or '').lower()}" not in gone]
    return ExtractionResult.model_validate(out)


def _pre_ground(ext: ExtractionResult, lines: list[dict], fallback: datetime) -> None:
    """Replace relative date phrases with the absolute date they meant when the
    user wrote them. "tomorrow" in a 2024 chat is a 2024 date, not today+1.
    The phrase is looked up in the batch's lines; failing that, the record's
    best-matching line; failing that, the batch's latest time."""
    def when_for(phrase: str, rec_text: str | None) -> datetime:
        low = phrase.lower()
        for ln in lines:
            if low in ln["text"].lower() and _at(ln.get("at")):
                return _at(ln["at"])
        if rec_text:
            src = _source_line(rec_text, lines)
            if src and _at(src.get("at")):
                return _at(src["at"])
        return fallback

    def fix(phrase: str | None, rec_text: str | None) -> str | None:
        if not phrase:
            return phrase
        g = ground(phrase, when_for(phrase, rec_text))
        if g.ok and g.value is not None:
            return g.value.date().isoformat()
        return phrase

    for rec in ext.records:
        txt = _rec_text(rec.model_dump())
        rec.when_phrase = fix(rec.when_phrase, txt)
        rec.due_phrase = fix(rec.due_phrase, txt)
    for occ in ext.occasions:
        occ.date_phrase = fix(occ.date_phrase, occ.name)


def commit_job(session, job: m.ImportJob, embedder, resolver, *, confidence_gate: float,
               excluded: list[str] | set[str] = (), include_sensitive: bool = False,
               picked: list[str] | None = None) -> dict:
    """Write the staged results into memory through persist_store. `excluded`
    holds preview keys the user unticked; `picked`, when given, is the full set
    of fact keys to keep (it overrides the default-unticked rules)."""
    if job.status != "ready":
        raise ValueError(f"import {job.id} is {job.status}, not ready")
    resolver = _ImportResolver(resolver)
    excluded = set(excluded)
    picked_set = set(picked) if picked is not None else None
    counts = {"records": 0, "people": 0, "places": 0, "items": 0, "occasions": 0}
    for batch in _done_batches(session, job.id):
        ext = _filtered(batch.extraction or {}, batch.seq, excluded, include_sensitive,
                        confidence_gate, picked_set)
        if not (ext.records or ext.people or ext.places or ext.items or ext.occasions):
            continue
        now = _batch_now(batch, job.created_at or _utc_now())
        _pre_ground(ext, batch.lines, now)
        res = persist_store(
            session, embedder, resolver,
            utterance_text=_batch_text(batch), source=f"import:{job.service}"[:16],
            captured_at=now, extraction=ext, now=now,
            confidence_gate=confidence_gate, confirmed=True,
        )
        rows = [("utterances", res.utterance_id), *res.created]
        for table, rid in rows:
            session.add(m.ImportRow(job_id=job.id, table_name=table, row_id=rid))
            if table in counts:
                counts[table] += 1
    job.status = "committed"
    job.committed_at = _utc_now()
    job.result = {"added": counts}
    session.flush()
    return counts


# --- undo ---------------------------------------------------------------------------

_ENTITY_MODELS = {"people": m.Person, "places": m.Place, "items": m.Item,
                  "occasions": m.Occasion}


def _still_used(session, table: str, eid: int) -> bool:
    """True when something outside this import now points at the entity."""
    if table == "people":
        checks = [exists().where(m.RecordPerson.person_id == eid),
                  exists().where(m.OccasionPerson.person_id == eid),
                  exists().where(m.Record.assigned_by_person_id == eid)]
        etype = "person"
    elif table == "places":
        checks = [exists().where(m.RecordPlace.place_id == eid)]
        etype = "place"
    elif table == "items":
        checks = [exists().where(m.RecordItem.item_id == eid)]
        etype = "item"
    else:
        checks = [exists().where(m.RecordOccasion.occasion_id == eid),
                  exists().where(m.OccasionPerson.occasion_id == eid)]
        etype = "occasion"
    checks.append(exists().where(m.FileEntityLink.etype == etype,
                                 m.FileEntityLink.entity_id == eid))
    return bool(session.execute(select(or_(*checks))).scalar())


def undo_job(session, job: m.ImportJob) -> dict:
    """Remove everything this import added. Rows are deleted through the ORM
    so memory sync records tombstones. An entity something else now uses
    (a later chat linked a record to it) is kept and counted as such."""
    if job.status != "committed":
        raise ValueError(f"import {job.id} is {job.status}, not committed")
    rows = session.execute(
        select(m.ImportRow.table_name, m.ImportRow.row_id).where(m.ImportRow.job_id == job.id)
    ).all()
    by: dict[str, list[int]] = {}
    for t, rid in rows:
        by.setdefault(t, []).append(rid)
    removed = {"records": 0, "people": 0, "places": 0, "items": 0, "occasions": 0}
    kept = 0
    for rid in by.get("records", []):
        obj = session.get(m.Record, rid)
        if obj is not None:
            session.delete(obj)
            removed["records"] += 1
    session.flush()
    for table in ("occasions", "people", "places", "items"):
        for rid in by.get(table, []):
            obj = session.get(_ENTITY_MODELS[table], rid)
            if obj is None:
                continue
            if _still_used(session, table, rid):
                kept += 1
                continue
            session.delete(obj)
            removed[table] += 1
        session.flush()
    for rid in by.get("utterances", []):
        obj = session.get(m.Utterance, rid)
        if obj is not None and not session.execute(
                select(exists().where(m.Record.source_utterance_id == rid))).scalar():
            session.delete(obj)
    job.status = "undone"
    job.undone_at = _utc_now()
    job.result = {**(job.result or {}), "removed": removed, "kept": kept}
    session.flush()
    return {"removed": removed, "kept": kept}


# --- summary ------------------------------------------------------------------------

def job_summary(job: m.ImportJob) -> dict:
    st = job.stats or {}
    return {
        "id": job.id, "service": job.service, "filename": job.filename,
        "status": job.status, "error": job.error,
        "total_batches": job.total_batches, "done_batches": job.done_batches,
        "model_calls": job.model_calls, "stats": st, "result": job.result,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "committed_at": job.committed_at.isoformat() if job.committed_at else None,
        "undone_at": job.undone_at.isoformat() if job.undone_at else None,
    }
