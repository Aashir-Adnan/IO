import datetime as dt

from fastapi.testclient import TestClient

from tests.conftest import requires_db
from io_assistant.orchestrator import Orchestrator
from io_assistant.conversation.store import ConversationStore
from io_assistant.service.app import create_app
from io_assistant.db import models as m

# Pinned: the "N tasks today" chip counts the UTC day, so a task due in two
# hours crossed midnight whenever the suite ran after 22:00 UTC.
NOW = dt.datetime(2026, 9, 10, 12, 0, tzinfo=dt.timezone.utc)


@requires_db
def test_standby_panel(config, fake_backend, db, monkeypatch):
    monkeypatch.setattr("io_assistant.service.panels._now", lambda: NOW)
    u = m.Utterance(text="x", source="text", captured_at=NOW)
    db.add(u)
    db.flush()
    db.add(m.Record(kind="task", domain="job", title="finish deck", status="open",
                    due_at=NOW + dt.timedelta(hours=2), attributes={},
                    source_utterance_id=u.id))
    db.add(m.Occasion(name="Priya's birthday",
                      date=(NOW + dt.timedelta(days=11)).date()))
    db.flush()
    app = create_app(config, orchestrator=Orchestrator(
        config, session_factory=lambda: db, backend=fake_backend),
        engine=db.get_bind(), conversations=ConversationStore(lambda: db))
    with TestClient(app) as c:
        sb = c.get("/standby").json()
    assert sb["stats"]["memories"] >= 1
    texts = " ".join(ch["text"] for ch in sb["chips"])
    assert "task" in texts and "Priya" in texts
