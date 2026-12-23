from fastapi.testclient import TestClient

from tests.conftest import requires_db
from io_assistant.orchestrator import Orchestrator
from io_assistant.service.app import create_app
from io_assistant.models_domain import ExtractionResult, ExtractedRecord
from io_assistant.db import models as m


def _stub_embedder(monkeypatch):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: type("E", (), {
        "embed_one": lambda self, t: [0.0] * 768,
        "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})())


def _app(config, fake_backend, db, monkeypatch, conf=0.2):
    _stub_embedder(monkeypatch)
    fake_backend.set_intent("store")
    fake_backend.set_extraction(ExtractionResult(records=[
        ExtractedRecord(kind="note", title="vague thing", confidence=conf)]))
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    return create_app(config, orchestrator=o, engine=db.get_bind())


@requires_db
def test_typed_yes_answers_a_store_gate_without_the_button(config, fake_backend, db, monkeypatch):
    app = _app(config, fake_backend, db, monkeypatch)
    with TestClient(app) as c:
        r1 = c.post("/utterance", json={"text": "maybe something"}).json()
        assert r1["kind"] == "gate" and r1["pending_token"]
        r2 = c.post("/utterance", json={"text": "yes please",
                                        "conversation_id": r1["conversation_id"]}).json()
    assert r2["kind"] == "ack"
    assert db.query(m.Record).filter_by(title="vague thing").count() == 1


@requires_db
def test_typed_no_declines_a_store_gate(config, fake_backend, db, monkeypatch):
    app = _app(config, fake_backend, db, monkeypatch)
    with TestClient(app) as c:
        r1 = c.post("/utterance", json={"text": "maybe something"}).json()
        r2 = c.post("/utterance", json={"text": "no",
                                        "conversation_id": r1["conversation_id"]}).json()
    assert "won't store" in r2["text"]
    assert db.query(m.Record).filter_by(title="vague thing").count() == 0


@requires_db
def test_a_new_request_drops_the_gate(config, fake_backend, db, monkeypatch):
    app = _app(config, fake_backend, db, monkeypatch)
    with TestClient(app) as c:
        r1 = c.post("/utterance", json={"text": "maybe something"}).json()
        tok = r1["pending_token"]
        r2 = c.post("/utterance", json={"text": "I bought a new bike yesterday afternoon",
                                        "conversation_id": r1["conversation_id"]}).json()
        assert r2["kind"] in ("gate", "ack")            # handled as its own message
        assert tok in app.state.pending                 # old gate untouched but unreachable by typing
        assert r1["conversation_id"] not in app.state.token_for or \
            app.state.token_for[r1["conversation_id"]][0] != tok


@requires_db
def test_typed_yes_in_another_chat_does_not_answer_this_chats_gate(config, fake_backend, db, monkeypatch):
    app = _app(config, fake_backend, db, monkeypatch)
    with TestClient(app) as c:
        r1 = c.post("/utterance", json={"text": "maybe something"}).json()
        other = c.post("/conversation").json()["conversation_id"]
        assert other != r1["conversation_id"]
        c.post("/utterance", json={"text": "yes", "conversation_id": other})
    assert db.query(m.Record).filter_by(title="vague thing").count() == 0
