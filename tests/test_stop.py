"""Stop button, backend: every phase ends safely, honestly and fast. Real
test DB, real sockets/files; the model and Gmail are the repo's fakes."""
from __future__ import annotations

import os
import socket
import threading
import time

import pytest
from fastapi.testclient import TestClient

from io_assistant import cancel
from io_assistant.agent import write as agent_write
from io_assistant.agent.audit import AgentAudit
from io_assistant.agent.fs import FsTools
from io_assistant.agent.loop import AgentLoop
from io_assistant.agent.types import ToolCall
from io_assistant.config import AgentConfig, DriveConfig, FilesConfig
from io_assistant.db import models as m
from io_assistant.drive.connector import DriveConnector
from io_assistant.drive.turn import DriveTurn, PendingDrive
from io_assistant.mail.client import Draft, GmailClient
from io_assistant.mail.turn import MailTurn, PendingMail
from io_assistant.orchestrator import Orchestrator
from io_assistant.service.app import create_app
from tests.conftest import requires_db
from tests.fake_drive import FakeDrive
from tests.fake_gmail import FakeGmailService, _Exec
from tests.test_drive_connector import FakeAuth

pytestmark = requires_db


def fds() -> int:
    return len(os.listdir("/proc/self/fd"))


def stop_later(tok, after=0.15):
    threading.Timer(after, tok.cancel).start()


# ---- the token itself ---------------------------------------------------------
def test_double_cancel_runs_closers_once_and_second_click_is_a_noop():
    tok, hits = cancel.CancelToken(), []
    with tok.on_cancel(lambda: hits.append(1)):
        assert tok.cancel() is True
        assert tok.cancel() is False
    assert hits == [1]
    with pytest.raises(cancel.TurnCancelled):
        tok.check()


def test_registry_stop_after_finish_stops_nothing():
    reg = cancel.TurnRegistry()
    with reg.turn():
        pass
    assert reg.stop() == 0 and not reg.running()


def test_stopped_text_is_honest_about_what_was_done():
    assert cancel.stopped_text([]) == "Stopped. Nothing was changed."
    t = cancel.stopped_text(["copied 3 of 9 files"])
    assert "copied 3 of 9 files" in t and t.startswith("Stopped.")


# ---- the agent: a copy of many files ------------------------------------------
@pytest.fixture
def tree(tmp_path):
    src = tmp_path / "Documents" / "Photos"
    src.mkdir(parents=True)
    for i in range(12):
        (src / f"p{i:02d}.bin").write_bytes(os.urandom(4000))
    (tmp_path / "Documents" / "Backup").mkdir()
    return tmp_path


def _agent(tree, db):
    files = FilesConfig(allowlist_roots=[str(tree / "Documents")])
    tools = FsTools(AccessGate_(files), files, AgentConfig(), registered_keys=lambda: set(),
                    home=tree, undo_root=tree / ".undo")
    loop = AgentLoop(None, tools, config=AgentConfig(), audit=AgentAudit(db))
    loop.grants.add(tree / "Documents")
    return loop


def AccessGate_(files):
    from io_assistant.files.paths import AccessGate
    return AccessGate(files)


def test_stop_mid_copy_keeps_whole_files_only_and_says_so(tree, db, monkeypatch):
    real, n = agent_write._copy_atomic, [0]

    def counting(s, d):
        n[0] += 1
        if n[0] == 4:                       # the user presses Stop during file 4
            tok.cancel()
        real(s, d)

    monkeypatch.setattr(agent_write, "_copy_atomic", counting)
    loop, tok, before = _agent(tree, db), cancel.CancelToken(), fds()
    call = ToolCall(id="c1", name="copy", args={"src": "~/Documents/Photos", "dst": "~/Documents/Backup"})
    with cancel.scope(tok), pytest.raises(cancel.TurnCancelled):
        loop.run_calls("copy my photos", [call])
    out = tree / "Documents" / "Backup"
    copied = sorted(p.name for p in out.rglob("*") if p.is_file())
    assert 1 <= len(copied) < 12                                   # some, not all
    assert not [p for p in out.rglob("*") if p.name.endswith(".io-part")]   # no partial file
    for p in out.rglob("*.bin"):                                   # every copied file is whole
        assert p.read_bytes() == (tree / "Documents" / "Photos" / p.name).read_bytes()
    text = cancel.stopped_text(tok.notes)
    assert f"copied {len(copied)} of 12 files" in text and "agent-undo" in text
    run = db.query(m.AgentRun).one()
    assert run.status == "stopped"                                 # the audit entry
    assert fds() <= before


def test_stop_inside_one_big_file_leaves_no_partial_destination(tree, monkeypatch):
    big = tree / "Documents" / "big.bin"
    big.write_bytes(os.urandom(5 << 20))
    tok = cancel.CancelToken()
    real, n = os.replace, [0]
    reads = []
    orig_check = cancel.check

    def check():                          # stop after the 2nd 1 MiB step
        reads.append(1)
        if len(reads) == 2:
            tok.cancel()
        orig_check()

    monkeypatch.setattr(agent_write.cancel, "check", check)
    dst = tree / "Documents" / "Backup" / "big.bin"
    with cancel.scope(tok), pytest.raises(cancel.TurnCancelled):
        agent_write._copy_atomic(big, dst)
    assert list(dst.parent.iterdir()) == []


# ---- Drive upload --------------------------------------------------------------
@pytest.fixture
def drive():
    d = FakeDrive()
    yield d
    d.close()


def _drive_turn(config, drive, home, **kw):
    config.sync.client_id, config.sync.client_secret = "cid", "csecret"
    config.drive = DriveConfig(download_dir=str(home / "dl"))
    conn = DriveConnector(config, auth=FakeAuth(), api=drive.base, token_uri=drive.token_uri,
                          sleep=lambda s: None)
    return DriveTurn(conn)


def _pending(files):
    from io_assistant.drive.turn import _fingerprint
    return PendingDrive("upload", files, "", "x", _fingerprint(files))


def test_stop_mid_upload_reports_how_many_went_up(config, drive, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    files = []
    for i in range(3):
        f = tmp_path / f"f{i}.txt"
        f.write_bytes(b"x" * 100)
        files.append(f)
    t = _drive_turn(config, drive, tmp_path)
    p = _pending(files)
    tok, seen = cancel.CancelToken(), []

    from io_assistant import progress
    real_emit = __import__("io_assistant.drive.turn", fromlist=["emit"]).emit

    def emit(stage, detail=""):             # the 2nd file starts: Stop
        seen.append(detail)
        if len(seen) == 2:
            tok.cancel()
        real_emit(stage, detail)

    monkeypatch.setattr("io_assistant.drive.turn.emit", emit)
    with cancel.scope(tok), pytest.raises(cancel.TurnCancelled):
        t.resolve(p, True)
    assert [f["name"] for f in drive.files.values() if f["name"].startswith("f")] == ["f0.txt"]
    assert "stopped after 1 of 3 files" in cancel.stopped_text(tok.notes)


def test_stop_while_the_upload_request_is_blocked_on_the_network(config, drive, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    f = tmp_path / "a.txt"
    f.write_bytes(b"x" * 100)
    t = _drive_turn(config, drive, tmp_path)
    drive.stall_uploads = True
    tok, before = cancel.CancelToken(), fds()
    threading.Thread(target=lambda: (drive.stalled.wait(5), tok.cancel()), daemon=True).start()
    t0 = time.monotonic()
    with cancel.scope(tok), pytest.raises(cancel.TurnCancelled):
        t.resolve(_pending([f]), True)
    assert time.monotonic() - t0 < 1.0                             # not the server's 10 s
    drive.release.set()
    assert "Nothing was uploaded to Drive" in cancel.stopped_text(tok.notes)
    time.sleep(0.2)
    assert fds() <= before + 1


# ---- Gmail ---------------------------------------------------------------------
class BlockingSend(FakeGmailService):
    """send() blocks on a socket the client's http object owns, like a real
    in-flight request; Stop shuts that socket and the call fails."""

    def __init__(self):
        super().__init__([])
        self.a, self.b = socket.socketpair()
        self.in_flight = threading.Event()
        svc = self

        class Conn:
            sock = svc.a

        class Http:
            connections = {"https:gmail": Conn()}

        self._http = Http()

    def users(self):
        real = super().users()
        svc = self

        class Msgs:
            def send(self, **kw):
                def block():
                    svc.in_flight.set()
                    if svc.a.recv(1) == b"":
                        raise ConnectionError("socket closed")
                    return {"id": "x"}
                return _Exec(block)

        class Users:
            def messages(self):
                return Msgs()

        return Users()


class _Conn:
    def __init__(self, svc):
        self.svc = svc

    def client(self):
        return GmailClient(self.svc)


def _mail_pending():
    d = Draft(to=("p@example.com",), subject="Hi", body="hello")
    return PendingMail("send", draft=d, digest=d.digest())


def test_stop_mid_send_is_reported_as_unknown_not_as_sent(tmp_path):
    svc = BlockingSend()
    t = MailTurn(_Conn(svc), None)
    tok = cancel.CancelToken()
    threading.Thread(target=lambda: (svc.in_flight.wait(5), tok.cancel()), daemon=True).start()
    t0 = time.monotonic()
    with cancel.scope(tok), pytest.raises(cancel.TurnCancelled):
        t.resolve(_mail_pending(), True)
    assert time.monotonic() - t0 < 1.0
    text = cancel.stopped_text(tok.notes)
    assert "can't tell whether" in text and "Sent to" not in text
    svc.a.close(); svc.b.close()


def test_stop_before_the_send_starts_says_nothing_was_sent():
    svc = BlockingSend()
    t = MailTurn(_Conn(svc), None)
    tok = cancel.CancelToken()
    tok.cancel()
    with cancel.scope(tok), pytest.raises(cancel.TurnCancelled):
        t.resolve(_mail_pending(), True)
    assert "nothing was sent" in cancel.stopped_text(tok.notes)
    svc.a.close(); svc.b.close()


# ---- the service: /stop ----------------------------------------------------------
class BlockingBackend:
    """A FakeBackend whose first model call blocks until Stop, like a model
    that is generating (the real streaming abort is in test_stop_model.py)."""

    def __new__(cls, fake):
        for name in ("route", "decide", "extract", "plan"):
            setattr(fake, name, cls._block)
        fake.entered = threading.Event()
        return fake

    @staticmethod
    def _block(*a, **k):
        raise AssertionError("replaced below")


def _blocking(fake):
    entered = threading.Event()

    def block(*a, **k):
        entered.set()
        tok = cancel.current.get()
        while not tok.is_set():
            time.sleep(0.005)
        tok.check()

    for name in ("route", "decide", "extract", "plan"):
        setattr(fake, name, block)
    fake.entered = entered
    return fake


def _stub_embedder(monkeypatch):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: type("E", (), {
        "embed_one": lambda self, t: [0.0] * 768,
        "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})())


@pytest.fixture
def svc(config, fake_backend, engine, monkeypatch):
    _stub_embedder(monkeypatch)
    from io_assistant.db.base import make_session_factory
    factory = make_session_factory(engine)
    o = Orchestrator(config, session_factory=factory, backend=_blocking(fake_backend))
    app = create_app(config, orchestrator=o, engine=engine)
    with TestClient(app) as c:
        c.fake = fake_backend
        yield c
    with engine.begin() as conn:
        for t in ("messages", "conversations", "utterances", "records"):
            conn.exec_driver_sql(f"DELETE FROM {t}")


def test_stop_during_the_model_call_ends_the_turn_in_under_a_second(svc):
    out = {}
    th = threading.Thread(target=lambda: out.update(r=svc.post("/utterance", json={"text": "note: buy milk"})))
    th.start()
    assert svc.fake.entered.wait(5)
    t0 = time.monotonic()
    r = svc.post("/stop")
    th.join(5)
    elapsed = time.monotonic() - t0
    assert r.json()["stopped"] == 1 and elapsed < 1.0
    body = out["r"].json()
    assert body["text"].startswith("Stopped.") and body["pending_token"] is None
    chat = svc.get(f"/conversation?id={body['conversation_id']}").json()
    assert "Stopped." in str(chat)                                  # the chat shows the line
    assert threading.active_count() < 25


def test_double_stop_and_stop_after_finish_are_harmless(svc):
    assert svc.post("/stop").json() == {"stopped": 0, "gates_dropped": 0}   # nothing running
    out = {}
    th = threading.Thread(target=lambda: out.update(r=svc.post("/utterance", json={"text": "note: x"})))
    th.start()
    assert svc.fake.entered.wait(5)
    a, b = svc.post("/stop").json(), svc.post("/stop").json()       # two quick clicks
    th.join(5)
    assert a["stopped"] + b["stopped"] == 1
    assert out["r"].status_code == 200
    assert svc.post("/stop").json()["stopped"] == 0                 # late click: nothing


def test_stop_discards_a_pending_approval_and_closes_its_session(svc):
    class Sess:
        closed = rolled = False

        def rollback(self):
            self.rolled = True

        def close(self):
            self.closed = True

    class Gate:
        session = Sess()

    svc.app.state.pending["tok"] = Gate()
    svc.app.state.token_for[svc.app.state.conversations.ensure_active(idle_min=30)] = ("tok", time.time())
    r = svc.post("/stop").json()
    assert r["gates_dropped"] == 1 and Gate.session.closed
    assert svc.app.state.pending == {} and svc.app.state.token_for == {}


def test_stop_while_a_web_page_is_slow_to_arrive():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from io_assistant.web.fetch import fetch_and_extract

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            time.sleep(3)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    tok = cancel.CancelToken()
    stop_later(tok)
    t0 = time.monotonic()
    with cancel.scope(tok), pytest.raises(cancel.TurnCancelled):
        fetch_and_extract(f"http://127.0.0.1:{srv.server_address[1]}/")
    assert time.monotonic() - t0 < 1.0
    srv.shutdown()
