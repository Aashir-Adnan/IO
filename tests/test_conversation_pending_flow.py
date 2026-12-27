"""'Continue the thread': IO asks, the user answers in their own words, the
original request carries on — per chat, persisted, expiring."""
import time

import pytest
from fastapi.testclient import TestClient

from tests.conftest import requires_db
from io_assistant.config import FilesConfig
from io_assistant.conversation.manager import ContextManager
from io_assistant.conversation.store import ConversationStore
from io_assistant.db import models as m
from io_assistant.orchestrator import Orchestrator
from io_assistant.service.app import create_app


@pytest.fixture(autouse=True)
def _no_real_embedder(monkeypatch, stub_embedder):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: stub_embedder)


@pytest.fixture
def world(config, tmp_path, monkeypatch, fake_backend, db):
    home = tmp_path / "_home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for parent in ("Documents", "Projects"):
        (tmp_path / parent / "Work").mkdir(parents=True)
        (tmp_path / parent / "Work" / "notes.txt").write_text(parent)
    config.files = FilesConfig(enabled=True, allowlist_roots=[str(tmp_path)],
                               thumbs_dir=str(tmp_path / "thumbs"))
    fake_backend.set_intent("file")
    orch = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    store = ConversationStore(lambda: db)
    app = create_app(config, orchestrator=orch, engine=db.get_bind(), conversations=store)
    return app, fake_backend, db, tmp_path


def _say(c, text, cid=None):
    body = {"text": text}
    if cid:
        body["conversation_id"] = cid
    r = c.post("/utterance", json=body)
    assert r.status_code == 200, r.text
    return r.json()


@requires_db
def test_the_pasted_example_open_work_folder_the_second_one(world):
    app, be, db, tmp = world
    with TestClient(app) as c:
        a = _say(c, "open my work folder")
        assert "found 2" in a["text"] and a["kind"] != "gallery"
        cid = a["conversation_id"]
        assert app.state.context.pending(cid) is not None
        calls_before = len(be.calls)
        b = _say(c, "the second one", cid)
        assert b["kind"] == "gallery" and "Opening Work" in b["text"], b
        # no model call to understand the answer or re-plan the request
        assert len(be.calls) == calls_before
        left = app.state.context.pending(cid)      # only the opened folder, for "pull it up"
        assert left is None or left.quiet
    # the choice is in the chat's summary state
    summ, *_ = app.state.context.state(cid)
    assert any("Work" in d for d in summ.decided)


@requires_db
def test_a_name_fragment_answers_too(world):
    app, be, db, tmp = world
    with TestClient(app) as c:
        cid = _say(c, "open my work folder")["conversation_id"]
        b = _say(c, "the one in Projects", cid)
        assert b["kind"] == "gallery"
        card = b["cards"][0]
        assert "Projects" in str(card)


@requires_db
def test_a_new_request_drops_the_question_silently(world):
    app, be, db, tmp = world
    with TestClient(app) as c:
        cid = _say(c, "open my work folder")["conversation_id"]
        b = _say(c, "what do I have on today?", cid)
        assert b["kind"] != "gallery" and "Opening" not in b["text"]   # a normal message
        assert app.state.context.pending(cid) is None


@requires_db
def test_pending_expires(world):
    app, be, db, tmp = world
    with TestClient(app) as c:
        cid = _say(c, "open my work folder")["conversation_id"]
        pq = app.state.context.pending(cid)
        pq.asked_at = time.time() - 700
        app.state.context.set_pending(cid, pq)
        assert app.state.context.pending(cid) is None
        assert _say(c, "the second one", cid)["kind"] != "gallery"   # no stale continuation


@requires_db
def test_pending_stays_in_its_own_chat(world):
    app, be, db, tmp = world
    with TestClient(app) as c:
        cid = _say(c, "open my work folder")["conversation_id"]
        other = c.post("/conversation").json()["conversation_id"]
        assert other != cid
        b = _say(c, "the second one", other)
        assert b["kind"] != "gallery"
        assert app.state.context.pending(other) is None
        assert app.state.context.pending(cid) is not None   # still waiting in its chat
        assert _say(c, "2", cid)["kind"] == "gallery"


@requires_db
def test_resuming_an_old_chat_restores_pending_and_summary(world):
    app, be, db, tmp = world
    with TestClient(app) as c:
        cid = _say(c, "open my work folder")["conversation_id"]
    # a "restart": a brand-new manager/app over the same database
    fresh = ContextManager(lambda: db)
    assert fresh.pending(cid).candidates[1].value["path"].endswith("Projects/Work")
    orch = Orchestrator(app.state.config, session_factory=lambda: db, backend=be)
    app2 = create_app(app.state.config, orchestrator=orch, engine=db.get_bind(),
                      conversations=ConversationStore(lambda: db))
    with TestClient(app2) as c:
        assert _say(c, "second", cid)["kind"] == "gallery"


@requires_db
def test_ambiguous_fragment_asks_again_then_a_number_works(world):
    app, be, db, tmp = world
    with TestClient(app) as c:
        cid = _say(c, "open my work folder")["conversation_id"]
        b = _say(c, "work", cid)                 # fits both
        assert "which one" in b["text"].lower()
        assert app.state.context.pending(cid) is not None
        assert _say(c, "1", cid)["kind"] == "gallery"


@requires_db
def test_no_cancels_the_open(world):
    app, be, db, tmp = world
    with TestClient(app) as c:
        cid = _say(c, "open my work folder")["conversation_id"]
        b = _say(c, "no", cid)
        assert "won't open" in b["text"]
        assert app.state.context.pending(cid) is None
