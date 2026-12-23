"""The background summariser never delays a chat turn and yields to it."""
import threading
import time

import pytest
from fastapi.testclient import TestClient

from tests.conftest import requires_db
from io_assistant.conversation.manager import ContextManager
from io_assistant.conversation.store import ConversationStore
from io_assistant.conversation.summariser import Summariser
from io_assistant.importer.worker import TurnGate
from io_assistant.orchestrator import Orchestrator
from io_assistant.service.app import create_app


def _chat(store, cid, n=12):
    for i in range(n):
        store.append(cid, "user", f"remind me to call Sana about item{i}")
        store.append(cid, "assistant", f"Added item{i}.", kind="ack")


def _make(db, be, **kw):
    gate = TurnGate(grace_s=0)
    mgr = ContextManager(lambda: db)
    s = Summariser(mgr, lambda: db, be, gate, every=4, idle_s=0, poll_s=0.01, **kw)
    return gate, mgr, s


@requires_db
def test_polish_writes_a_gist_when_idle(db, fake_backend):
    store = ConversationStore(lambda: db)
    cid = store.create()
    _chat(store, cid)
    fake_backend.set_gist_polish("The user is tracking reminders for Sana.")
    gate, mgr, s = _make(db, fake_backend)
    assert s.step(cid) == "polished"
    assert "tracking reminders for Sana" in mgr.context(cid)
    assert fake_backend.last_gist_input[1].count("\n") >= 3      # the folded turns


@requires_db
def test_no_model_call_for_a_short_chat(db, fake_backend):
    store = ConversationStore(lambda: db)
    cid = store.create()
    _chat(store, cid, 3)
    gate, mgr, s = _make(db, fake_backend)
    assert s.step(cid) == "done"
    assert "summarize_chat" not in fake_backend.calls          # the fold alone was enough


@requires_db
def test_polish_off_means_deterministic_only(db, fake_backend):
    store = ConversationStore(lambda: db)
    cid = store.create()
    _chat(store, cid)
    gate, mgr, s = _make(db, fake_backend, polish=False)
    assert s.step(cid) == "done"
    assert "summarize_chat" not in fake_backend.calls
    assert not mgr.state(cid)[0].empty()


@requires_db
def test_a_user_turn_aborts_a_running_polish_and_it_retries_after(db, fake_backend):
    store = ConversationStore(lambda: db)
    cid = store.create()
    _chat(store, cid)
    fake_backend.set_gist_polish("late gist", delay=5.0)
    gate, mgr, s = _make(db, fake_backend)
    s._backend.set_interrupt(lambda: False)
    out = []
    t = threading.Thread(target=lambda: out.append(s.step(cid)))
    t.start()
    for _ in range(200):                      # wait until the model call is running
        if "summarize_chat" in fake_backend.calls:
            break
        time.sleep(0.01)
    t0 = time.monotonic()
    with gate.busy():                         # a user message arrives
        t.join(timeout=2)
        yielded_in = time.monotonic() - t0
    assert out == ["preempted"] and yielded_in < 0.5
    assert getattr(fake_backend, "gist_aborted", False)
    assert mgr.state(cid)[1] == ""            # nothing half-written
    # the quiet moment comes: it retries and succeeds
    fake_backend.set_gist_polish("a gist after the turn")
    assert s.step(cid) == "polished"
    assert "after the turn" in mgr.context(cid)


@requires_db
def test_not_idle_waits_instead_of_calling_the_model(db, fake_backend):
    store = ConversationStore(lambda: db)
    cid = store.create()
    _chat(store, cid)
    gate, mgr, s = _make(db, fake_backend)
    with gate.busy():
        assert s.step(cid) == "waiting"
    assert "summarize_chat" not in fake_backend.calls


@requires_db
def test_a_slow_unyielding_summary_does_not_delay_a_turn(config, fake_backend, db, monkeypatch):
    """Worst case: the model call ignores the interrupt for 3 s. A turn still
    answers at its normal speed, because the turn never waits on it."""
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: type("E", (), {
        "embed_one": lambda self, t: [0.0] * 768,
        "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})())
    store = ConversationStore(lambda: db)
    cid = store.create()
    _chat(store, cid, 14)
    fake_backend.set_intent("query")
    fake_backend.set_plan({"subqueries": [], "answer_shape": "text"})
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    app = create_app(config, orchestrator=o, engine=db.get_bind(), conversations=store)
    with TestClient(app) as c:
        def turn():
            t0 = time.perf_counter()
            r = c.post("/utterance", json={"text": "and last week?", "conversation_id": cid})
            assert r.status_code == 200
            return time.perf_counter() - t0
        base = min(turn() for _ in range(3))

        fake_backend.set_gist_polish("slow", delay=3.0)
        fake_backend.set_interrupt = lambda fn: None  # ignores the abort signal
        s = app.state.summariser
        s._backend, s._polish = fake_backend, True
        s._every, s._idle_s = 2, 0
        app.state.turn_gate.grace_s = 0
        th = threading.Thread(target=lambda: s.step(cid))
        th.start()
        for _ in range(300):
            if "summarize_chat" in fake_backend.calls:
                break
            time.sleep(0.01)
        during = min(turn() for _ in range(3))
        assert th.is_alive()                         # the summary really was still running
        th.join()
    assert during < base + 0.25, (base, during)
