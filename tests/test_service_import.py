from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from io_assistant.db import models as m
from io_assistant.models_domain import ExtractedPerson, ExtractedRecord, ExtractionResult
from io_assistant.orchestrator import Orchestrator
from io_assistant.service.app import create_app
from tests.conftest import requires_db
from tests.importer_fixtures import (
    GEMINI_HTML, chatgpt_export, claude_export, dumps, gemini_export, zip_bytes,
)


def _stub_embedder(monkeypatch):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: type("E", (), {
        "embed_one": lambda self, t: [0.0] * 768,
        "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})())


def _app(config, fake_backend, db, monkeypatch):
    _stub_embedder(monkeypatch)
    fake_backend.set_extraction(ExtractionResult(
        people=[ExtractedPerson(name="Sara", confidence=0.9)],
        records=[ExtractedRecord(kind="note", domain="social", title="wife Sara",
                                 people=["Sara"], confidence=0.9)]))
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    return create_app(config, orchestrator=o, engine=db.get_bind(), import_backend=fake_backend)


def _drain(app):
    while app.state.import_worker.step():
        pass


@requires_db
def test_full_flow_chatgpt_zip(config, fake_backend, db, monkeypatch):
    app = _app(config, fake_backend, db, monkeypatch)
    with TestClient(app) as c:
        assert len(c.get("/import/help").json()["services"]) == 3
        r = c.post("/import", files={"file": ("export.zip", zip_bytes(
            {"conversations.json": dumps(chatgpt_export())}), "application/zip")})
        assert r.status_code == 200, r.text
        job = r.json()
        assert job["service"] == "chatgpt" and job["status"] == "running"
        assert c.post("/import", files={"file": ("x.json", dumps(claude_export()))}).status_code == 409
        _drain(app)
        st = c.get(f"/import/{job['id']}").json()
        assert st["status"] == "ready" and st["model_calls"] == 1
        assert fake_backend.calls.count("extract") == 1
        pv = c.get(f"/import/{job['id']}/preview").json()
        assert pv["summary"]["people"] == 1 and pv["summary"]["facts"] == 1
        r = c.post(f"/import/{job['id']}/commit", json={"excluded": []})
        assert r.status_code == 200 and r.json()["status"] == "committed"
        assert db.execute(select(m.Record).where(m.Record.title == "wife Sara")).first()
        assert c.post(f"/import/{job['id']}/commit", json={}).status_code == 409
        r = c.post(f"/import/{job['id']}/undo")
        assert r.json()["status"] == "undone"
        assert not db.execute(select(m.Record).where(m.Record.title == "wife Sara")).first()
        assert c.get("/imports").json()["jobs"][0]["id"] == job["id"]


@requires_db
def test_claude_and_gemini_uploads(config, fake_backend, db, monkeypatch):
    app = _app(config, fake_backend, db, monkeypatch)
    with TestClient(app) as c:
        for name, data, service in (
            ("data.zip", zip_bytes({"conversations.json": dumps(claude_export())}), "claude"),
            ("takeout.zip", zip_bytes({"Takeout/My Activity/Gemini Apps/MyActivity.json":
                                       dumps(gemini_export())}), "gemini"),
            ("MyActivity.html", GEMINI_HTML, "gemini"),
        ):
            r = c.post("/import", files={"file": (name, data)})
            assert r.status_code == 200, r.text
            assert r.json()["service"] == service
            assert c.post(f"/import/{r.json()['id']}/cancel").json()["status"] == "cancelled"


@requires_db
def test_rejects_non_exports(config, fake_backend, db, monkeypatch):
    app = _app(config, fake_backend, db, monkeypatch)
    with TestClient(app) as c:
        r = c.post("/import", files={"file": ("notes.json", '{"hello": 1}')})
        assert r.status_code == 400
        assert c.get("/import/99999").status_code == 404


def test_turn_gate_holds_the_worker_during_and_just_after_a_turn():
    from io_assistant.importer.worker import TurnGate
    gate = TurnGate(grace_s=60)
    assert gate.idle()
    with gate.busy():
        assert not gate.idle()
    assert not gate.idle()          # inside the grace period
    gate.grace_s = 0
    assert gate.idle()


@requires_db
def test_chat_turn_marks_gate_busy(config, fake_backend, db, monkeypatch):
    app = _app(config, fake_backend, db, monkeypatch)
    seen = []
    orig = app.state.orchestrator.handle

    def spy(*a, **k):
        seen.append(app.state.turn_gate.idle())
        return orig(*a, **k)
    app.state.orchestrator.handle = spy
    fake_backend.set_intent("unknown")
    with TestClient(app) as c:
        c.post("/utterance", json={"text": "hello"})
    assert seen == [False]


@requires_db
def test_backend_down_pauses_then_resume(config, fake_backend, db, monkeypatch):
    app = _app(config, fake_backend, db, monkeypatch)
    real = fake_backend.extract

    def down(*a, **k):
        raise ConnectionError("ollama not running")
    fake_backend.extract = down
    with TestClient(app) as c:
        job = c.post("/import", files={"file": ("x.json", dumps(claude_export()))}).json()
        app.state.import_worker.step()
        st = c.get(f"/import/{job['id']}").json()
        assert st["status"] == "paused" and "reachable" in st["error"]
        fake_backend.extract = real
        assert c.post(f"/import/{job['id']}/resume").json()["status"] == "running"
        _drain(app)
        assert c.get(f"/import/{job['id']}").json()["status"] == "ready"


@requires_db
def test_paste_text_flow(config, fake_backend, db, monkeypatch):
    app = _app(config, fake_backend, db, monkeypatch)
    with TestClient(app) as c:
        h = c.get("/import/help").json()
        assert "one fact per line" in h["prompt"]
        r = c.post("/import/text", json={"text": "- My wife is Sara.\n- I live in Lahore."})
        assert r.status_code == 200, r.text
        job = r.json()
        assert job["service"] == "paste" and job["stats"]["kept"] == 2
        _drain(app)
        c.post(f"/import/{job['id']}/commit", json={})
        utt = db.execute(select(m.Utterance).where(m.Utterance.source == "import:paste")).scalar_one()
        assert "Sara" in utt.text
        assert c.post("/import/text", json={"text": "   "}).status_code == 400
        assert c.post("/import/text", json={"text": "x" * 2_000_001}).status_code == 413


def test_imports_always_use_the_local_model(config):
    """Imports never go to the cloud, whatever the chat backend is."""
    from io_assistant.backend.local import LocalBackend
    from io_assistant.service.imports import make_import_backend
    for provider in ("local", "anthropic", "hybrid"):
        cfg = config.model_copy(update={"backend": config.backend.model_copy(update={"provider": provider})})
        b = make_import_backend(cfg)
        assert isinstance(b, LocalBackend) and b._model == cfg.backend.instruct_model
    cfg = config.model_copy(update={"importer": config.importer.model_copy(update={"model": "qwen3:8b"})})
    assert make_import_backend(cfg)._model == "qwen3:8b"
