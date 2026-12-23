"""Folder names -> paths, and verb aliases, for file commands (no model)."""
import datetime as dt

import pytest

from tests.conftest import requires_db
from io_assistant.config import FilesConfig
from io_assistant.db import models as m
from io_assistant.files.aliases import REGISTER_ALIASES, rearrange_requested
from io_assistant.files.command import classify_file_command
from io_assistant.files.folders import find_folders, parse_folder_phrase
from io_assistant.files.paths import AccessGate
from io_assistant.orchestrator import Orchestrator


# ---- aliases ---------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "Organise my Documents folder", "organize my Documents folder",
    "Catalogue my invoices folder", "catalog my invoices folder",
    "Scan my Documents folder", "Add my Documents folder",
    "Index my Documents folder", "watch my Documents folder",
])
def test_aliases_register(text):
    c = classify_file_command(text)
    assert c.action == "register" and c.path is None
    assert c.phrase and "folder" in c.phrase.lower()


def test_alias_table_is_central():
    assert {"organise", "organize", "catalogue", "catalog", "scan", "add"} <= set(REGISTER_ALIASES)


def test_bare_add_and_scan_need_a_folder():
    assert classify_file_command("scan my passport").action != "register"
    assert classify_file_command("add milk to my list").action != "register"


def test_rearrange_detected():
    assert rearrange_requested("organise my Documents and rename the files")
    assert rearrange_requested("organize my Downloads, move everything by year")
    assert not rearrange_requested("organise my Documents folder")


# ---- phrase parsing --------------------------------------------------------
@pytest.mark.parametrize("phrase,segs", [
    ("my Documents folder", ["document"]),
    ("the invoices folder", ["invoice"]),
    ("Documents/Clients", ["document", "client"]),
    ("the invoices folder in Clients", ["client", "invoice"]),
    ("my Tax_Returns directory", ["tax return"]),
    ("my tax-returns folder", ["tax return"]),
])
def test_parse_folder_phrase(phrase, segs):
    assert parse_folder_phrase(phrase) == segs


# ---- resolver over temp trees ---------------------------------------------
@pytest.fixture
def tree(tmp_path):
    home = tmp_path / "home"
    for p in ("Documents/Clients/invoices", "Documents/Clients/Zed/Deep/Deeper/invoices", "Work/invoices",
              "Documents/Taxes", "Pictures/Trip", "Work/Clients",
              ".hidden/Documents", "Documents/node_modules/Documents",
              "proj/.venv/lib/Documents", "Documents/Taxes/2025"):
        (home / p).mkdir(parents=True)
    (tmp_path / "outside" / "Documents").mkdir(parents=True)
    return home


def _cfg(home, **kw):
    return FilesConfig(allowlist_roots=[str(home)], **kw)


@requires_db
def test_one_match_and_depth_and_skips(db, tree):
    cfg = _cfg(tree)
    r = find_folders("my Documents folder", db, AccessGate(cfg), cfg, home=tree)
    assert r.kind == "one" and r.path == tree / "Documents"       # not hidden / node_modules / .venv


@requires_db
def test_several_invoices_then_narrowed(db, tree):
    cfg = _cfg(tree)
    r = find_folders("the invoices folder", db, AccessGate(cfg), cfg, home=tree)
    assert r.kind == "many"
    assert set(r.candidates) == {tree / "Documents/Clients/invoices", tree / "Work/invoices"}
    r = find_folders("the invoices folder in Work", db, AccessGate(cfg), cfg, home=tree)
    assert r.kind == "one" and r.path == tree / "Work/invoices"


@requires_db
def test_ambiguous_clients(db, tree):
    cfg = _cfg(tree)
    r = find_folders("Clients folder", db, AccessGate(cfg), cfg, home=tree)
    assert r.kind == "many"
    assert set(r.candidates) == {tree / "Documents/Clients", tree / "Work/Clients"}


@requires_db
def test_multi_segment_disambiguates(db, tree):
    cfg = _cfg(tree)
    r = find_folders("Documents/Clients", db, AccessGate(cfg), cfg, home=tree)
    assert r.kind == "one" and r.path == tree / "Documents/Clients"
    r = find_folders("the Clients folder in Work", db, AccessGate(cfg), cfg, home=tree)
    assert r.kind == "one" and r.path == tree / "Work/Clients"


@requires_db
def test_depth_limit(db, tree):
    cfg = _cfg(tree)
    r = find_folders("Deeper", db, AccessGate(cfg), cfg, home=tree)
    assert r.kind == "none"          # Documents/Clients/Zed/Deep/Deeper is 5 levels


@requires_db
def test_plural_singular_case_separators(db, tree):
    (tree / "Tax_Returns").mkdir()
    cfg = _cfg(tree)
    for p in ("my tax returns folder", "TAX-RETURN", "tax_returns"):
        r = find_folders(p, db, AccessGate(cfg), cfg, home=tree)
        assert r.kind == "one" and r.path.name == "Tax_Returns", p
    r = find_folders("taxes", db, AccessGate(cfg), cfg, home=tree)
    assert r.kind == "one" and r.path.name == "Taxes"


@requires_db
def test_none_offers_closest(db, tree):
    cfg = _cfg(tree)
    r = find_folders("Tax folder", db, AccessGate(cfg), cfg, home=tree)
    assert r.kind in ("one", "many")                      # Taxes
    r = find_folders("Documnts", db, AccessGate(cfg), cfg, home=tree)
    assert r.kind == "none" and tree / "Documents" in r.suggestions


@requires_db
def test_outside_allowlist_unreachable_for_gate_only(db, tree, tmp_path):
    cfg = FilesConfig(allowlist_roots=[str(tree / "Pictures")])
    gate = AccessGate(cfg)
    r = find_folders("Documents", db, gate, cfg, home=tree, include_home=False)
    assert r.kind == "none"
    r = find_folders("Trip", db, gate, cfg, home=tree, include_home=False)
    assert r.kind == "one"


@requires_db
def test_io_private_dirs_skipped(db, tmp_path):
    home = tmp_path / "h"
    (home / ".local/share/io/Documents").mkdir(parents=True)
    (home / "Documents").mkdir()
    cfg = _cfg(home)
    r = find_folders("Documents", db, AccessGate(cfg), cfg, home=home,
                     private=[home / ".local/share/io"])
    assert r.kind == "one" and r.path == home / "Documents"


# ---- orchestrator ----------------------------------------------------------
@pytest.fixture(autouse=True)
def _no_real_embedder(monkeypatch, stub_embedder):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: stub_embedder)


def _handle(orch, db, text):
    return orch._handle_in_session(
        db, text, source="text", captured_at=dt.datetime.now(dt.timezone.utc),
        confirmed=False, pending=None)


@pytest.fixture
def orch(db, config, fake_backend, tree, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", classmethod(lambda cls: tree))
    config.files = FilesConfig(enabled=True, allowlist_roots=[str(tree / "Pictures")])
    fake_backend.set_intent("file")
    (tree / "Documents" / "a.txt").write_text("hello")
    return Orchestrator(config, session_factory=lambda: db, backend=fake_backend)


@requires_db
@pytest.mark.parametrize("text", ["Organise my Documents folder", "Index my Documents folder"])
def test_orchestrator_indexes_home_folder(db, orch, tree, text):
    res = _handle(orch, db, text)
    assert res.intent_kind == "ack", res.message
    assert str(tree / "Documents") in res.message
    assert db.query(m.FileNode).filter_by(registered_root=True).count() == 1
    if text.startswith("Organise"):
        assert "never move or rename" in res.message


@requires_db
def test_orchestrator_rearrange_is_declined_politely(db, orch, tree):
    res = _handle(orch, db, "Organise my Documents folder and rename the files")
    assert "don't move or rename" in res.message or "never move or rename" in res.message
    assert (tree / "Documents" / "a.txt").exists()      # nothing was moved


@requires_db
def test_orchestrator_asks_with_candidates_then_one(db, orch, tree):
    res = _handle(orch, db, "Index the Clients folder")
    assert res.intent_kind == "unknown"
    assert str(tree / "Documents/Clients") in res.message and str(tree / "Work/Clients") in res.message
    assert "full path" not in res.message.lower()
    res = _handle(orch, db, "Index the Clients folder in Work")
    assert res.intent_kind == "ack" and str(tree / "Work/Clients") in res.message


@requires_db
def test_orchestrator_none_offers_names_then_path(db, orch, tree):
    res = _handle(orch, db, "Index my Documnts folder")
    assert "Documents" in res.message and "path" in res.message.lower()


# ---- gap 3 -----------------------------------------------------------------
@requires_db
@pytest.mark.parametrize("text", [
    "I need everything I have on Marlow & Finch",
    "everything about Marlow & Finch",
    "what do I have on Marlow & Finch?",
])
def test_everything_on_name_searches_files(db, config, fake_backend, tmp_path, text):
    config.files = FilesConfig(enabled=True, allowlist_roots=[str(tmp_path)])
    fake_backend.set_file_answer("Three files tagged Marlow & Finch.")
    nodes = []
    for i in range(3):
        p = tmp_path / f"mf{i}.txt"
        p.write_text("quarterly engagement letter")
        n = m.FileNode(path=str(p), path_key=str(p), kind="file", status="ok", title=f"mf{i}")
        db.add(n); db.flush()
        db.add(m.FileTag(file_id=n.id, term="Marlow & Finch", norm="marlow & finch",
                         kind="topic", media_kind=None, source="summary"))
    db.flush()
    orch = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    res = _handle(orch, db, text)
    assert res.cards and res.cards[0].type == "files"
    assert res.intent_kind == "files" and not res.miss
    assert "nothing on" not in res.message.lower()


@pytest.mark.parametrize("text", [
    "what do I have on Friday", "what do I have on my plate", "what do I have on today",
    "everything about my day", "what do I have on 5 January"])
def test_everything_shape_ignores_calendar_phrases(text):
    from io_assistant.files.everything import everything_subject
    assert everything_subject(text) is None


@requires_db
def test_everything_without_file_hits_falls_back_to_memory(db, config, fake_backend, tmp_path):
    config.files = FilesConfig(enabled=True, allowlist_roots=[str(tmp_path)])
    orch = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    res = _handle(orch, db, "I need everything I have on Marlow & Finch")
    assert res.intent != "file" and not res.cards      # unchanged path: nothing to add


@requires_db
def test_register_precheck_skips_router_and_split(db, orch, tree, fake_backend):
    fake_backend.set_intent("query")                 # the router would get this wrong
    res = _handle(orch, db, "Organise my Documents folder and rename the files")
    assert res.intent_kind == "ack" and "never move or rename" in res.message
    assert "route" not in fake_backend.calls and "split_message" not in fake_backend.calls
    assert (tree / "Documents" / "a.txt").exists()


@requires_db
def test_remember_a_slash_is_not_a_folder_command(db, orch, fake_backend):
    fake_backend.set_intent("query")
    res = _handle(orch, db, "remember to ask mum/dad about it")
    assert res.intent_kind != "ack" or "Indexed" not in res.message
