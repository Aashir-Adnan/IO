from tests.conftest import requires_db
from io_assistant.conversation.store import ConversationStore


@requires_db
def test_conversation_lifecycle(db):
    store = ConversationStore(lambda: db)
    cid = store.ensure_active()
    assert store.active_id() == cid

    store.append(cid, "user", "what work do I have today?")
    store.append(cid, "assistant", "Two tasks are open.", kind="answer", intent="query")
    store.append(cid, "user", "and Sana?")

    turns = store.recent_turns(cid, n=6)
    assert [t.role for t in turns] == ["user", "assistant", "user"]
    assert turns[0].text == "what work do I have today?"

    hist = store.history(cid)
    assert hist[0]["text"] == "and Sana?"  # newest first
    assert len(hist) == 3

    convs = store.list_conversations()
    assert convs[0]["id"] == cid
    assert convs[0]["title"] == "what work do I have today?"
    assert convs[0]["message_count"] == 3


@requires_db
def test_an_idle_conversation_is_not_resumed(db):
    # without a conversation id, IO continues only a recent conversation; an
    # old one stays in history and a new message starts a fresh one
    import datetime as dt
    from io_assistant.db import models as m

    store = ConversationStore(lambda: db)
    old = store.ensure_active()
    store.append(old, "user", "What are my tasks today?")
    assert store.ensure_active(idle_min=30) == old           # still fresh
    db.get(m.Conversation, old).last_at = (
        dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2))
    db.commit()
    new = store.ensure_active(idle_min=30)
    assert new != old
    assert store.title(new) is None
    store.append(new, "user", "hi")
    assert store.title(new) == "hi"
    assert store.title(old) == "What are my tasks today?"


@requires_db
def test_empty_conversations_are_hidden_from_history(db):
    # "New chat" makes an empty conversation; until a message lands in it,
    # it is not an "Untitled" row in the history
    store = ConversationStore(lambda: db)
    used = store.create()
    store.append(used, "user", "dinner plans")
    store.create()
    ids = [c["id"] for c in store.list_conversations()]
    assert ids == [used]


@requires_db
def test_fresh_reuses_an_empty_conversation(db):
    # pressing New chat twice doesn't pile up empty conversations
    store = ConversationStore(lambda: db)
    a = store.fresh()
    b = store.fresh()
    assert a == b
    store.append(b, "user", "hello")
    c = store.fresh()
    assert c != b
    assert store.active_id() == c       # the fresh one is the active one


@requires_db
def test_resumable_includes_a_fresh_empty_chat(db):
    # "New chat" makes an empty conversation (hidden from history). Restarting
    # the app must resume THAT one, not the older chat that is listed.
    store = ConversationStore(lambda: db)
    old = store.ensure_active()
    store.append(old, "user", "earlier today")
    assert store.resumable(30) == old
    new = store.fresh()
    assert store.resumable(30) == new != old
    assert store.resumable(0) is None or store.resumable(0) == new  # idle rule still applies
