from fastapi.testclient import TestClient

from tests.conftest import requires_db
from io_assistant.orchestrator import Orchestrator
from io_assistant.conversation.store import ConversationStore
from io_assistant.service.app import create_app
from io_assistant.db import models as m


def _stub(monkeypatch):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: type("E", (), {
        "embed_one": lambda self, t: [0.0] * 768,
        "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})())


@requires_db
def test_two_turns_persist_and_follow_up_has_context(config, fake_backend, db, monkeypatch):
    _stub(monkeypatch)
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    store = ConversationStore(lambda: db)
    app = create_app(config, orchestrator=o, engine=db.get_bind(), conversations=store)

    fake_backend.set_intent("query")
    fake_backend.set_plan({"subqueries": [], "answer_shape": "text"})
    with TestClient(app) as c:
        r1 = c.post("/utterance", json={"text": "where did I see Nafay?"})
        cid = r1.json()["conversation_id"]
        assert r1.json()["kind"] in ("answer", "unknown")
        c.post("/utterance", json={"text": "and last week?", "conversation_id": cid})

    assert "Nafay" in (fake_backend.last_context or "")
    assert db.query(m.Message).filter_by(conversation_id=cid).count() == 4

    with TestClient(app) as c:
        hist = c.get("/conversation", params={"id": cid}).json()["messages"]
    assert len(hist) == 4
    assert [msg["role"] for msg in hist] == ["assistant", "user", "assistant", "user"]
    assert hist[1]["text"] == "and last week?"  # newest first


@requires_db
def test_new_conversation_and_list(config, fake_backend, db):
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    app = create_app(config, orchestrator=o, engine=db.get_bind(),
                     conversations=ConversationStore(lambda: db))
    with TestClient(app) as c:
        new = c.post("/conversation").json()["conversation_id"]
        c.post("/utterance", json={"text": "hello there", "conversation_id": new})
        convs = c.get("/conversations").json()
    assert any(cv["id"] == new and cv["title"] == "hello there" for cv in convs)


@requires_db
def test_reply_carries_its_conversation_title(config, fake_backend, db, monkeypatch):
    _stub(monkeypatch)
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    app = create_app(config, orchestrator=o, engine=db.get_bind(),
                     conversations=ConversationStore(lambda: db))
    fake_backend.set_intent("query")
    fake_backend.set_plan({"subqueries": [], "answer_shape": "text"})
    with TestClient(app) as c:
        new = c.post("/conversation").json()["conversation_id"]
        r = c.post("/utterance", json={"text": "hi", "conversation_id": new}).json()
        assert r["conversation_title"] == "hi"
        r2 = c.post("/utterance", json={"text": "and more", "conversation_id": new}).json()
        assert r2["conversation_title"] == "hi"


@requires_db
def test_no_id_after_a_long_gap_starts_a_new_conversation(config, fake_backend, db, monkeypatch):
    import datetime as dt
    _stub(monkeypatch)
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    app = create_app(config, orchestrator=o, engine=db.get_bind(),
                     conversations=ConversationStore(lambda: db))
    fake_backend.set_intent("query")
    fake_backend.set_plan({"subqueries": [], "answer_shape": "text"})
    with TestClient(app) as c:
        a = c.post("/utterance", json={"text": "What are my tasks today?"}).json()
        db.get(m.Conversation, a["conversation_id"]).last_at = (
            dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=3))
        db.commit()
        b = c.post("/utterance", json={"text": "hi"}).json()
    assert b["conversation_id"] != a["conversation_id"]
    assert b["conversation_title"] == "hi"


@requires_db
def test_ws_turn_failure_sends_an_error_frame_and_keeps_the_socket(config, fake_backend, db, monkeypatch):
    _stub(monkeypatch)
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    store = ConversationStore(lambda: db)
    app = create_app(config, orchestrator=o, engine=db.get_bind(), conversations=store)
    calls = {"n": 0}
    real = o.handle

    def boom(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("model fell over")
        return real(*a, **kw)

    monkeypatch.setattr(o, "handle", boom)
    fake_backend.set_intent("query")
    fake_backend.set_plan({"subqueries": [], "answer_shape": "text"})
    with TestClient(app) as c, c.websocket_connect("/ws") as ws:
        ws.send_json({"text": "where did I see Nafay?"})
        frame = ws.receive_json()
        while frame["type"] == "progress":
            frame = ws.receive_json()
        assert frame["type"] == "error"
        assert "model fell over" not in frame["message"]       # no raw exception
        ws.send_json({"text": "and last week?"})               # socket still works
        frame = ws.receive_json()
        while frame["type"] == "progress":
            frame = ws.receive_json()
        assert frame["type"] == "answer"


@requires_db
def test_active_conversation_after_new_chat_is_the_new_empty_one(config, fake_backend, db):
    # Regression: New chat, then the app restarts. /conversations hides the
    # empty chat, so startup used to fall back to the previous one.
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    app = create_app(config, orchestrator=o, engine=db.get_bind(),
                     conversations=ConversationStore(lambda: db))
    with TestClient(app) as c:
        old = c.post("/conversation").json()["conversation_id"]
        c.post("/utterance", json={"text": "hello there", "conversation_id": old})
        new = c.post("/conversation").json()["conversation_id"]
        assert new != old
        assert [cv["id"] for cv in c.get("/conversations").json()] == [old]
        assert c.get("/conversation/active").json() == {"conversation_id": new, "title": None}
        # a message with no id (phone, wake) also lands in the new chat
        r = c.post("/utterance", json={"text": "and this"}).json()
        assert r["conversation_id"] == new
