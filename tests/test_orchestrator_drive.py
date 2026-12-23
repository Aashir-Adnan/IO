"""Drive in chat through the orchestrator: no model call, uploads gated, a
disconnected Drive never touches the network."""
from __future__ import annotations

import datetime as dt

import pytest

from io_assistant.config import DriveConfig
from io_assistant.drive.connector import DriveConnector
from io_assistant.drive.turn import PendingDrive
from io_assistant.orchestrator import Orchestrator
from tests.conftest import StubEmbedder, requires_db
from tests.fake_drive import FakeDrive
from tests.test_drive_connector import FakeAuth

pytestmark = requires_db

NOW = dt.datetime(2026, 12, 23, 18, 0, tzinfo=dt.timezone.utc)


@pytest.fixture()
def drive():
    d = FakeDrive()
    yield d
    d.close()


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    return h


def orch(config, fake_backend, db, drive, home, *, auth=None):
    config.sync.client_id, config.sync.client_secret = "cid", "csecret"
    config.drive = DriveConfig(download_dir=str(home / "Downloads" / "IO"))
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    o._embedder = StubEmbedder()
    o.drive = DriveConnector(config, auth=auth or FakeAuth(), api=drive.base,
                             token_uri=drive.token_uri, sleep=lambda s: None)
    return o


def ask(o, text, pending=None):
    return o.handle(text, captured_at=NOW, pending=pending)


def test_list_is_answered_with_no_model_call(config, fake_backend, db, drive, home):
    drive.add("notes.txt", b"x")
    r = ask(orch(config, fake_backend, db, drive, home), "what's in my Drive?")
    assert fake_backend.calls == [] and r.intent == "drive"
    assert "notes.txt" in r.message


def test_upload_is_a_gate_and_allow_sends_it(config, fake_backend, db, drive, home):
    (home / "r.txt").write_bytes(b"hello")
    o = orch(config, fake_backend, db, drive, home)
    r = ask(o, "upload ~/r.txt to my Drive")
    assert r.intent_kind == "gate" and isinstance(r.pending, PendingDrive)
    assert fake_backend.calls == [] and not drive.files
    done = ask(o, "yes", pending=r.pending)
    assert "Uploaded 1 file" in done.message and drive.named("r.txt")
    assert fake_backend.calls == []


def test_declining_uploads_nothing(config, fake_backend, db, drive, home):
    (home / "r.txt").write_bytes(b"hello")
    o = orch(config, fake_backend, db, drive, home)
    r = ask(o, "upload ~/r.txt to my Drive")
    done = ask(o, "no", pending=r.pending)
    assert "nothing was uploaded" in done.message and not drive.files


def test_ordinary_messages_are_not_hijacked(config, fake_backend, db, drive, home):
    o = orch(config, fake_backend, db, drive, home)
    for t in ("I need to back up my hard drive", "what's in my Documents folder"):
        assert o._drive_precheck(db, t, source="text", captured_at=NOW) is None
    assert drive.requests == []


def test_disconnected_drive_opens_no_socket(config, fake_backend, db, drive, home):
    o = orch(config, fake_backend, db, drive, home, auth=FakeAuth(token=None))
    r = ask(o, "what's in my Drive")
    assert "Connect Drive files" in r.message
    assert drive.requests == [] and drive.token_requests == []


def test_a_paused_agent_upload_asks_for_allow_in_plain_words(config, fake_backend, db, drive, home):
    from io_assistant.agent.types import AgentResult, PendingApproval, ToolCall

    o = orch(config, fake_backend, db, drive, home)
    res = AgentResult("paused", "", [], pending=PendingApproval(
        kind="drive_upload", folder="IO uploads", call=ToolCall("c1", "drive_upload", {}),
        detail="upload /h/a.txt (1 file, 5 B) to Drive: IO uploads"))
    r = o._agent_outcome(object(), db, res)
    assert r.intent_kind == "gate"
    assert "upload /h/a.txt" in r.message and "Allow this upload?" in r.message
