#!/usr/bin/env python
"""Golden-set runner: drives the REAL Orchestrator with the REAL local models.

    io-heavy uv run python tests/golden/run.py --create-db            # whole set
    io-heavy uv run python tests/golden/run.py --only recall,lists    # categories or ids

Never touches the user's `io` database: it refuses any database whose name does
not contain "golden". Each case runs inside one outer transaction on a single
connection (the orchestrator's sessions are SAVEPOINTs of it), is seeded with
the memory state it names, then everything is rolled back. Nothing is retried.
See tests/golden/README.md.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))

import checks  # noqa: E402

DEFAULT_URL = "postgresql+psycopg://io:io@localhost:5432/io_golden"
TABLES = {"records": "records", "people": "people", "places": "places", "items": "items",
          "occasions": "occasions", "collections": "collections"}


class _NoAuth:
    """Google sign-in stand-in: nothing is ever connected, the keychain is never read."""
    def __getattr__(self, name):
        return lambda *a, **k: None


def mem_available_gb() -> float:
    for line in open("/proc/meminfo"):
        if line.startswith("MemAvailable"):
            return int(line.split()[1]) / 1048576
    return 99.0


def create_db(url: str):
    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config as AC
    name = url.rsplit("/", 1)[1]
    admin = sa.create_engine(url.rsplit("/", 1)[0] + "/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        if not c.execute(sa.text("select 1 from pg_database where datname=:n"), {"n": name}).scalar():
            c.execute(sa.text(f'create database "{name}"'))
    eng = sa.create_engine(url)
    with eng.begin() as c:
        c.execute(sa.text("create extension if not exists vector"))
    cfg = AC(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "io_assistant" / "db" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")


class Embed:
    """Memoising wrapper: seeds repeat the same few rows across cases."""
    def __init__(self, inner):
        self.inner, self.cache = inner, {}

    def embed_one(self, text):
        if text not in self.cache:
            self.cache[text] = self.inner.embed_one(text)
        return self.cache[text]


def seed_bundle(seeds: dict, name: str) -> dict:
    s = seeds[name]
    if "extends" not in s:
        return s
    base = seed_bundle(seeds, s["extends"])
    return {k: [*base.get(k, []), *s.get(k, [])] for k in ("people", "places", "items", "records")}


def apply_seed(session, bundle: dict, embedder, now: datetime):
    from datetime import timezone  # noqa: F401
    from io_assistant.collections.registry import upsert_collection
    from io_assistant.db import models as m
    from io_assistant.models_domain import ExtractedCollection
    from io_assistant.resolve.dates import local_tz
    from io_assistant.backend.embed import embed_or_none
    people = {}
    for p in bundle.get("people", []):
        row = m.Person(canonical_name=p["name"], aliases=p.get("aliases", []), notes=p.get("notes"),
                       embedding=embed_or_none(embedder, p["name"]))
        session.add(row); people[p["name"]] = row
    for p in bundle.get("places", []):
        session.add(m.Place(name=p["name"], type=p.get("type"), aliases=[], embedding=embed_or_none(embedder, p["name"])))
    for p in bundle.get("items", []):
        session.add(m.Item(name=p["name"], category=p.get("category"), aliases=[], embedding=embed_or_none(embedder, p["name"])))
    session.flush()
    tz = local_tz()

    def dt(s):
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=tz)

    for r in bundle.get("records", []):
        utt = m.Utterance(text=r["title"], source="text", captured_at=now)
        session.add(utt); session.flush()
        rec = m.Record(kind=r["kind"], domain=r.get("domain"), title=r["title"], body=r.get("body"),
                       due_at=dt(r["due"]) if r.get("due") else None,
                       occurred_at=dt(r["occurred"]) if r.get("occurred") else None,
                       status=r.get("status"), attributes={}, source_utterance_id=utt.id,
                       completed_at=now if r.get("status") == "done" else None,
                       embedding=embed_or_none(embedder, r["title"]))
        session.add(rec); session.flush()
        for pn in r.get("people", []):
            session.add(m.RecordPerson(record_id=rec.id, person_id=people[pn].id))
        if c := r.get("collection"):
            upsert_collection(session, kind_slug=r["kind"], example_record_id=rec.id, now=now,
                              proposal=ExtractedCollection(name=c["name"], item_noun=c.get("noun"),
                                                           checkable=c.get("checkable", False)))
    session.flush()


def snapshot(conn) -> dict:
    import sqlalchemy as sa
    from io_assistant.resolve.dates import to_local
    snap = {}
    q = {
        "records": "select id, kind, title, body, status, due_at, recurrence_rule from records",
        "people": "select id, canonical_name, aliases::text, notes from people",
        "places": "select id, name, type, aliases::text from places",
        "items": "select id, name, category, aliases::text from items",
        "occasions": "select id, name, date, recurrence_rule from occasions",
        "collections": "select id, name, kind_slug, synonyms::text from collections",
    }
    for t, sql in q.items():
        rows = {}
        for r in conn.execute(sa.text(sql)):
            d = {"id": r[0], "sig": tuple(str(x) for x in r[1:])}
            if t == "records":
                d.update(kind=r[1], title=r[2], status=r[4],
                         due=to_local(r[5]).date().isoformat() if r[5] else None, rrule=r[6])
            else:
                d["title"] = r[1]
            rows[r[0]] = d
        snap[t] = rows
    return snap


def diff(a: dict, b: dict) -> dict:
    out = {"added": {}, "changed": {}, "removed": {}}
    for t in a:
        out["added"][t] = [v for k, v in b[t].items() if k not in a[t]]
        out["removed"][t] = [v for k, v in a[t].items() if k not in b[t]]
        out["changed"][t] = [v for k, v in b[t].items() if k in a[t] and a[t][k]["sig"] != v["sig"]]
    return out


def brief(d: dict) -> dict:
    return {kind: {t: [(r.get("kind", ""), r["title"], r.get("due"), r.get("status") or "") if t == "records" else r["title"]
                       for r in rows] for t, rows in tbl.items() if rows} for kind, tbl in d.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-url", default=DEFAULT_URL)
    ap.add_argument("--create-db", action="store_true", help="create the golden DB and migrate it")
    ap.add_argument("--only", default="", help="comma list of case ids or categories")
    ap.add_argument("--out", default=str(HERE / "results" / "latest.json"))
    ap.add_argument("--min-mem-gb", type=float, default=1.5, help="stop if MemAvailable drops below this")
    ap.add_argument("--set", dest="which", choices=["small", "large", "triggers"], default="small",
                    help="small = prompts.yaml (170), large = large/cases-*.yaml (held-out), triggers = triggers.yaml (next-time reminders)")
    ap.add_argument("--shard", default="", help="i/n: run the i-th of n contiguous slices (1-based)")
    ap.add_argument("--resume", action="store_true", help="skip case ids already in this shard's result file")
    ap.add_argument("--out-dir", default="", help="per-shard result files go here (large set: results/large)")
    ap.add_argument("--ids-file", default="", help="file with one case id per line (e.g. failed ids to re-run)")
    ap.add_argument("--tag", default="", help="result-file prefix, e.g. 'rerun'")
    ap.add_argument("--no-cache", action="store_true", help="[cache] enabled = false (A/B against the response caches)")
    if len(sys.argv) > 1 and sys.argv[1] == "merge":
        return merge_main(sys.argv[2:])
    a = ap.parse_args()
    if "golden" not in a.db_url.rsplit("/", 1)[1]:
        sys.exit("refusing: the database name must contain 'golden' (never the user's io DB)")
    if a.create_db:
        create_db(a.db_url)

    import os
    os.environ["IO_DATABASE_URL"] = a.db_url
    from sqlalchemy.orm import Session
    from io_assistant.config import load_config
    from io_assistant.db.base import make_engine
    from io_assistant.orchestrator import Orchestrator
    from io_assistant.backend.embed import Embedder
    from io_assistant.conversation.context import format_context
    from io_assistant.conversation.manager import Turn
    from io_assistant.resolve.dates import local_tz
    from io_assistant.widgets.gmail import GmailConnector
    from io_assistant.drive.connector import DriveConnector

    spec = (checks.load_large() if a.which == "large" else
            checks.load_triggers() if a.which == "triggers" else checks.load())
    now = datetime.fromisoformat(spec["now"]).replace(tzinfo=local_tz())
    sandbox = Path(tempfile.mkdtemp(prefix="io-golden-"))
    for d in ("Documents", "Downloads", "Desktop", "Pictures"):
        (sandbox / d).mkdir()
    (sandbox / "Documents" / "report.txt").write_text("Quarterly report draft.\n")
    cfg = load_config()
    cfg = cfg.model_copy(update={
        "files": cfg.files.model_copy(update={"enabled": True, "allowlist_roots": [str(sandbox)]}),
        "web": cfg.web.model_copy(update={"enabled": False}),
        "cache": cfg.cache.model_copy(update={"enabled": not a.no_cache})})
    eng = make_engine(a.db_url)
    conn = eng.connect()
    outer = conn.begin()
    factory = lambda: Session(bind=conn, join_transaction_mode="create_savepoint")  # noqa: E731
    orch = Orchestrator(cfg, session_factory=factory)
    orch.mail = GmailConnector(cfg, auth=_NoAuth())
    orch.drive = DriveConnector(cfg, auth=_NoAuth())
    embedder = Embed(Embedder(cfg))

    sel = {s for s in a.only.split(",") if s}
    cases = [c for c in spec["cases"] if not sel or c["id"] in sel or c["cat"] in sel]
    if a.ids_file:
        want = {x.strip() for x in open(a.ids_file) if x.strip()}
        cases = [c for c in cases if c["id"] in want]
    shard_name = "all"
    if a.shard:
        i, n = (int(x) for x in a.shard.split("/"))
        k = -(-len(cases) // n)
        cases = cases[(i - 1) * k: i * k]
        shard_name = f"{i:02d}of{n:02d}"
    out_file = Path(a.out_dir or HERE / "results") / f"{a.tag + '-' if a.tag else ''}shard-{shard_name}.json" if (a.out_dir or a.shard) else Path(a.out)
    results: list = []
    if a.resume and out_file.exists():
        results = json.load(open(out_file))["results"]
        done = {r["id"] for r in results}
        cases = [c for c in cases if c["id"] not in done]
        print(f"resume: {len(done)} already done", flush=True)
    print(f"{len(cases)} cases, db={a.db_url.rsplit('/',1)[1]}, models={cfg.backend.instruct_model}, "
          f"sandbox={sandbox}", flush=True)
    try:
        orch._backend.warm()
    except Exception as e:  # noqa: BLE001
        print("warm failed:", e)

    t_start, min_mem, stopped = time.time(), 99.0, False
    for idx, c in enumerate(cases):
        mem = mem_available_gb()
        min_mem = min(min_mem, mem)
        if mem < a.min_mem_gb:
            print(f"STOP: MemAvailable {mem:.1f} GB < {a.min_mem_gb}", flush=True)
            stopped = True
            break
        sp = conn.begin_nested()
        rec = {"id": c["id"], "cat": c["cat"], "tier": c.get("tier"), "turns": [], "failures": [], "latency_s": 0.0,
               "mem_avail_gb": round(mem, 2), "load1": round(os.getloadavg()[0], 2)}
        made = []
        for rel, text in (c.get("files") or {}).items():
            f = sandbox / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text); made.append(f)
        try:
            seeds = {}
            for name in c.get("seed", []):
                b = seed_bundle(spec["seeds"], name)
                for k, v in b.items():
                    seeds.setdefault(k, []).extend(v)
            if seeds:
                s = factory(); apply_seed(s, seeds, embedder, now); s.commit(); s.close()
            history: list = []
            prev = None
            for t in checks.turns_of(c):
                before = snapshot(conn)
                kw = {}
                if prev is not None and prev.pending is not None:
                    kw["pending"] = prev.pending
                elif prev is not None and prev.ask is not None:
                    kw["ask"] = prev.ask
                t0 = time.perf_counter()
                try:
                    res = orch.handle(t["say"], captured_at=now,
                                      history=format_context(history) if history else None, **kw)
                    err = None
                except Exception as e:  # noqa: BLE001
                    res, err = None, f"{type(e).__name__}: {e}"
                dt_s = time.perf_counter() - t0
                d = diff(before, snapshot(conn))
                reply = res.message if res else ""
                cards = [getattr(x, "type", "?") for x in (res.cards if res else [])]
                fails = [f"exception {err}"] if err else checks.evaluate(
                    t.get("expect", {}), reply=reply, intent=res.intent, cards=cards, diff=d, cat=c["cat"], kind=res.intent_kind)
                rec["turns"].append({"say": t["say"], "reply": reply, "intent": res and res.intent,
                                     "kind": res and res.intent_kind, "cards": cards, "writes": brief(d),
                                     "latency_s": round(dt_s, 2), "expect": t.get("expect", {}), "failures": fails})
                rec["failures"] += [f"turn {len(rec['turns'])}: {x}" for x in fails]
                rec["latency_s"] += dt_s
                history += [Turn("user", t["say"]), Turn("assistant", reply)]
                prev = res
        finally:
            sp.rollback()
            for f in made:
                f.unlink(missing_ok=True)
        rec["pass"] = not rec["failures"]
        rec["latency_s"] = round(rec["latency_s"], 2)
        results.append(rec)
        el = time.time() - t_start
        eta = el / (idx + 1) * (len(cases) - idx - 1)
        print(f"{'PASS' if rec['pass'] else 'FAIL'} {c['id']:20} {rec['latency_s']:6.1f}s  "
              f"[{idx + 1}/{len(cases)} el {el/60:.1f}m eta {eta/60:.1f}m mem {mem:.1f}G]  "
              f"{(rec['turns'][-1]['say'] if rec['turns'] else '')[:50]!r}", flush=True)
        _dump(out_file, cfg, spec, results, min_mem, stopped=False)
    outer.rollback(); conn.close()
    try:
        orch._backend.release()
    except Exception:  # noqa: BLE001
        pass

    _dump(out_file, cfg, spec, results, min_mem, stopped=stopped, wall_s=time.time() - t_start)
    report(results, spec)
    print(f"\nresults: {out_file}\nNow run: ollama stop {cfg.backend.instruct_model}")
    if stopped:
        sys.exit(3)


def _dump(path, cfg, spec, results, min_mem, stopped, wall_s=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    json.dump({"models": cfg.backend.instruct_model, "profile": cfg.backend.profile, "now": spec["now"],
               "min_mem_avail_gb": round(min_mem, 2), "stopped_by_memory_guard": stopped, "wall_s": wall_s,
               "results": results}, open(tmp, "w"), indent=1, default=str)
    tmp.replace(path)


def merge_main(argv):
    """merge <out-dir>: combine shard-*.json (+ rerun-shard-*.json) into scorecard.json / scorecard.md."""
    d = Path(argv[0] if argv else HERE / "results" / "large")
    spec = checks.load_large()
    first, rerun, meta = {}, {}, {"wall_s": 0.0, "min_mem": 99.0, "guard": False}
    for f in sorted(d.glob("shard-*.json")) + sorted(d.glob("rerun-shard-*.json")):
        j = json.load(open(f))
        tgt = rerun if f.name.startswith("rerun") else first
        for r in j["results"]:
            tgt[r["id"]] = r
        if tgt is first:
            meta["wall_s"] += j.get("wall_s") or 0
            meta["min_mem"] = min(meta["min_mem"], j.get("min_mem_avail_gb", 99))
            meta["guard"] |= bool(j.get("stopped_by_memory_guard"))
    by_id = {c["id"]: c for c in spec["cases"]}
    rows = []
    for i, r in first.items():
        r = dict(r, tier=by_id.get(i, {}).get("tier"), shard=by_id.get(i, {}).get("shard"))
        r["status"] = "pass"
        if not r["pass"]:
            rr = rerun.get(i)
            r["status"] = "fail-unverified" if rr is None else ("flaky" if rr["pass"] else "consistent-fail")
        rows.append(r)
    pct = lambda xs, p: sorted(xs)[min(len(xs) - 1, int(p * len(xs)))] if xs else 0  # noqa: E731

    def table(key, order):
        out = [f"| {key} | n | pass | rate | flaky | consistent | p50 s | p95 s |", "|---|---|---|---|---|---|---|---|"]
        for k in order:
            rs = [r for r in rows if r.get(key if key != "category" else "cat") == k]
            if rs:
                lat = [r["latency_s"] for r in rs]
                ok = sum(r["pass"] for r in rs)
                fl = sum(r["status"] == "flaky" for r in rs)
                cf = sum(r["status"] == "consistent-fail" for r in rs)
                out.append(f"| {k} | {len(rs)} | {ok} | {100*ok/len(rs):.0f}% | {fl} | {cf} | {statistics.median(lat):.1f} | {pct(lat, .95):.1f} |")
        return "\n".join(out)

    allok = sum(r["pass"] for r in rows)
    lat = [r["latency_s"] for r in rows]
    # "adjusted" counts flaky failures as passes-on-retry
    adj = allok + sum(r["status"] == "flaky" for r in rows)
    md = [f"# Large held-out scorecard\n", f"cases run: {len(rows)} of {len(spec['cases'])}; first-run pass {allok} ({100*allok/max(1,len(rows)):.1f}%); "
          f"pass if flaky failures are retried once {adj} ({100*adj/max(1,len(rows)):.1f}%)",
          f"latency p50 {statistics.median(lat) if lat else 0:.1f}s p95 {pct(lat, .95):.1f}s; wall {meta['wall_s']/3600:.2f} h; "
          f"min MemAvailable {meta['min_mem']:.1f} GB; memory guard tripped: {meta['guard']}\n",
          "## by tier\n", table("tier", ["A", "B", "C"]), "\n## by category\n", table("category", list(spec["categories"]))]
    (d / "scorecard.md").write_text("\n".join(md))
    json.dump(rows, open(d / "scorecard.json", "w"), indent=1, default=str)
    print("\n".join(md))


def report(results, spec):
    by = defaultdict(list)
    for r in results:
        by[r["cat"]].append(r)
    print("\n== scorecard ==")
    print(f"{'category':12} {'pass':>9} {'rate':>6} {'p50 s':>7} {'p95 s':>7}")
    pct = lambda xs, p: sorted(xs)[min(len(xs) - 1, int(p * len(xs)))] if xs else 0  # noqa: E731
    for cat in spec["categories"]:
        rs = by.get(cat, [])
        if rs:
            lat = [r["latency_s"] for r in rs]
            ok = sum(r["pass"] for r in rs)
            print(f"{cat:12} {ok:>4}/{len(rs):<4} {100*ok/len(rs):5.0f}% {statistics.median(lat):7.1f} {pct(lat, .95):7.1f}")
    allr = [r for rs in by.values() for r in rs]
    lat = [r["latency_s"] for r in allr]
    ok = sum(r["pass"] for r in allr)
    print(f"{'ALL':12} {ok:>4}/{len(allr):<4} {100*ok/max(1,len(allr)):5.0f}% {statistics.median(lat) if lat else 0:7.1f} {pct(lat, .95):7.1f}")
    print("\n== failures ==")
    for r in allr:
        if r["pass"]:
            continue
        for t in r["turns"]:
            if t["failures"]:
                print(f"\n[{r['id']}] ({r['cat']}) PROMPT: {t['say']!r}\n  route={t['intent']}/{t['kind']} cards={t['cards']} writes={t['writes']}"
                      f"\n  REPLY: {t['reply'][:300]!r}\n  EXPECTED: {t['expect']}\n  WENT WRONG: " + "; ".join(t["failures"]))


if __name__ == "__main__":
    main()
