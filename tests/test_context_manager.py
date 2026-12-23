"""Managed per-chat context: summary + recent turns within budgets, per-chat."""
import pytest

from tests.conftest import requires_db
from io_assistant.conversation.budgets import BUDGETS, WINDOW
from io_assistant.conversation.manager import ContextManager, for_call
from io_assistant.conversation.store import ConversationStore


def _long_chat(store, cid, turns=60):
    store.append(cid, "user", "my passport expires on 14 March 2027")
    store.append(cid, "assistant", "Noted — your passport expires 14 March 2027.", kind="ack")
    store.append(cid, "user", "open my taxes folder")
    store.append(cid, "assistant", "Opening Taxes — 12 item(s).", kind="gallery")
    for i in range(turns):
        store.append(cid, "user", f"remind me to water plant{i} on the balcony")
        store.append(cid, "assistant", f"Added: water plant{i}.", kind="ack")
    store.append(cid, "user", "what did we say about my passport?")


@requires_db
def test_fifty_plus_turns_stay_within_budget_and_keep_the_key_facts(db):
    store, mgr = ConversationStore(lambda: db), ContextManager(lambda: db)
    cid = store.create()
    _long_chat(store, cid, 60)
    ctx = mgr.context(cid)
    assert "passport" in ctx and "14 March 2027" in ctx          # early fact survived
    assert "taxes folder" in ctx.lower()                                        # file/folder in play
    assert "what did we say about my passport?" in ctx           # newest turn verbatim
    for call, b in BUDGETS.items():
        out = for_call(ctx, call)
        assert len(out) <= b.total + 40, (call, len(out))
    assert len(for_call(ctx, "route")) < len(for_call(ctx, "agent"))
    assert len(mgr.state(cid)[0].to_json().__repr__()) < 4000    # the stored summary stays small


@requires_db
def test_older_turns_fold_and_the_window_is_verbatim(db):
    store, mgr = ConversationStore(lambda: db), ContextManager(lambda: db)
    cid = store.create()
    _long_chat(store, cid, 20)
    mgr.context(cid)
    summ, _, covered, _ = mgr.state(cid)
    assert summ.folded == 2 * 20 + 4 + 1 - WINDOW
    turns = mgr.context(cid).turns
    assert len(turns) == WINDOW and turns[-1].text.startswith("what did we say")


@requires_db
def test_short_chat_is_just_the_turns(db):
    store, mgr = ConversationStore(lambda: db), ContextManager(lambda: db)
    cid = store.create()
    store.append(cid, "user", "hi Sana")
    store.append(cid, "assistant", "Hello!")
    ctx = mgr.context(cid)
    assert str(ctx) == "you: hi Sana\nio: Hello!"       # unchanged from before


@requires_db
def test_each_chat_has_its_own_context(db):
    store, mgr = ConversationStore(lambda: db), ContextManager(lambda: db)
    a, b = store.create(), store.create()
    _long_chat(store, a, 15)
    store.append(b, "user", "plan a trip to Porto")
    ca, cb = mgr.context(a), mgr.context(b)
    assert "passport" in ca and "Porto" not in ca
    assert "Porto" in cb and "passport" not in cb and "Earlier in this chat" not in cb
    assert mgr.state(b)[0].empty()


@requires_db
def test_a_resumed_chat_gets_its_summary_back(db):
    store = ConversationStore(lambda: db)
    cid = store.create()
    _long_chat(store, cid, 15)
    ContextManager(lambda: db).context(cid)
    again = ContextManager(lambda: db).context(cid)       # a new process, same database
    assert "14 March 2027" in again and "Earlier in this chat" in again


@requires_db
def test_catch_up_is_idempotent_and_incremental(db):
    store, mgr = ConversationStore(lambda: db), ContextManager(lambda: db)
    cid = store.create()
    _long_chat(store, cid, 10)
    assert mgr.catch_up(cid) is True
    assert mgr.catch_up(cid) is False
    store.append(cid, "assistant", "ok")
    store.append(cid, "user", "and then call Dana")
    assert mgr.catch_up(cid) is True


@requires_db
def test_the_orchestrator_calls_get_the_right_sized_context(db, config, fake_backend, monkeypatch):
    from io_assistant.orchestrator import Orchestrator
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: type("E", (), {
        "embed_one": lambda self, t: [0.0] * 768,
        "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})())
    store, mgr = ConversationStore(lambda: db), ContextManager(lambda: db)
    cid = store.create()
    _long_chat(store, cid, 30)
    ctx = mgr.context(cid)
    fake_backend.set_intent("query")
    fake_backend.set_plan({"subqueries": [], "answer_shape": "text"})
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    o.handle("and last week?", history=ctx)
    assert fake_backend.last_context
    assert len(fake_backend.last_context) <= BUDGETS["respond"].total + 400   # + routing preamble
