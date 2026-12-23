"""Mail in chat, end to end through the orchestrator against the real test DB
and a fake Gmail service: deterministic routing, templated answers, and the
send gate (no send without Allow; Allow sends exactly the shown draft)."""
from __future__ import annotations

import datetime as dt

import pytest

from io_assistant.db import models as m
from io_assistant.mail.turn import PendingMail
from io_assistant.orchestrator import Orchestrator
from io_assistant.widgets.gmail import MailUnavailable
from tests.conftest import StubEmbedder, requires_db
from tests.fake_gmail import FakeGmailService, decode_raw, message

pytestmark = requires_db

NOW = dt.datetime(2026, 12, 13, 18, 0, tzinfo=dt.timezone.utc)

SANA = message("m1", frm="Sana Ahmed <sana@example.com>", subject="Dinner",
               body="See you at 8? Also the lease is up for renewal.", thread="t1")
BANK = message("m2", frm="Bank <alerts@bank.example>", subject="Statement ready",
               body="Your statement is ready.", unread=False)


def by_sender(q, ms):
    if "from:" not in q:
        return ms
    import re
    mm = re.search(r'from:(?:"([^"]+)"|(\S+))', q)
    who = (mm.group(1) or mm.group(2)).lower()
    return [x for x in ms if who in next(h["value"] for h in x["payload"]["headers"]
                                         if h["name"] == "From").lower()]


class FakeConnector:
    def __init__(self, svc=None, reason=None):
        self.svc, self.reason = svc, reason

    def client(self):
        if self.reason:
            raise MailUnavailable(self.reason)
        from io_assistant.mail.client import GmailClient
        return GmailClient(self.svc)


@pytest.fixture
def svc():
    return FakeGmailService([SANA, BANK], matches=by_sender)


def orch(config, fake_backend, db, conn):
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    o._embedder = StubEmbedder()
    o.mail = conn
    return o


def ask(o, text, pending=None):
    return o.handle(text, captured_at=NOW, pending=pending)


def test_mail_question_is_answered_without_any_model_call(config, fake_backend, db, svc):
    db.add(m.Person(canonical_name="Sana Ahmed", aliases=["Sana"]))
    db.flush()
    o = orch(config, fake_backend, db, FakeConnector(svc))
    r = ask(o, "any email from sana?")
    assert fake_backend.calls == []                       # deterministic: no route/plan/phrase
    assert r.intent == "mail" and r.pending is None
    assert svc.queries == ['from:"Sana Ahmed"']
    assert "1 email from Sana Ahmed" in r.message and "Dinner" in r.message
    assert svc.get_formats == ["metadata"]                # listing never reads bodies


def test_nothing_found_is_a_template(config, fake_backend, db, svc):
    r = ask(orch(config, fake_backend, db, FakeConnector(svc)), "any unread email from Zed today?")
    assert r.message == "No unread emails from Zed today."
    assert fake_backend.calls == []


def test_summary_is_one_model_call_over_bodies(config, fake_backend, db, svc):
    fake_backend.set_mail_summary("Sana asked about dinner and the lease.")
    r = ask(orch(config, fake_backend, db, FakeConnector(svc)), "summarise my unread emails")
    assert fake_backend.calls == ["summarize_mail"]
    assert r.message == "Sana asked about dinner and the lease."
    assert "is:unread" in svc.queries[0]
    assert fake_backend.last_mail[0]["body"].startswith("See you at 8?")


def test_a_mail_question_runs_the_read_loop_and_answers(config, fake_backend, db):
    from io_assistant.agent.types import AgentTurn, ToolCall
    marjo = message("e1", frm="Marjo Virtanen <marjo@s3.example>", subject="Your contract",
                    body="Your contract is extended to June 2027.")
    svc = FakeGmailService([marjo])
    fake_backend.set_agent_turns([
        AgentTurn(text="", tool_calls=[ToolCall(id="c1", name="read_mail", args={"id": "e1"})]),
        AgentTurn(text="Marjo says your contract is extended to June 2027."),
    ])
    r = ask(orch(config, fake_backend, db, FakeConnector(svc)),
            "What was the last email update from Marjo from S3 regarding my employment")
    assert r.intent == "mail" and r.intent_kind == "answer"
    assert r.message == "Marjo says your contract is extended to June 2027."
    assert fake_backend.calls == ["agent_step", "agent_step"]     # no route / plan / decide
    assert "full" in svc.get_formats


def test_not_connected_says_how_to_fix_it(config, fake_backend, db):
    for reason, words in [("not_connected", "Connect"), ("reconnect", "Reconnect"),
                          ("not_set_up", "config.local.toml")]:
        r = ask(orch(config, fake_backend, db, FakeConnector(reason=reason)), "any email from Sana?")
        assert words in r.message and r.intent_kind == "error"
        assert [c.type for c in r.cards] == ["connect"] and r.cards[0].feature == "gmail"
        assert r.cards[0].state == reason


def test_gmail_errors_surface(config, fake_backend, db):
    svc = FakeGmailService([SANA], fail=OSError("quota exceeded"))
    r = ask(orch(config, fake_backend, db, FakeConnector(svc)), "any email from Sana?")
    assert r.intent_kind == "error" and "quota exceeded" in r.message


def test_without_gmail_mail_words_route_as_before(config, fake_backend, db):
    from io_assistant.models_domain import Plan, Step
    fake_backend.set_decide(Plan(steps=[Step(kind="unknown")]))
    config.agent.enabled = False
    r = ask(orch(config, fake_backend, db, None), "any email from Sana?")
    assert r.intent != "mail"


# --- the send gate ------------------------------------------------------------

def test_reply_waits_for_approval_and_sends_exactly_the_shown_draft(config, fake_backend, db, svc):
    fake_backend.set_composed({"subject": "ignored for replies", "body": "Hi Sana, I'll be late."})
    o = orch(config, fake_backend, db, FakeConnector(svc))
    r = ask(o, "reply to Sana saying I'll be late")
    assert r.intent_kind == "gate" and isinstance(r.pending, PendingMail)
    assert svc.sent == []                                  # nothing until Allow
    assert "sana@example.com" in r.message and "Re: Dinner" in r.message
    assert "Hi Sana, I'll be late." in r.message
    assert fake_backend.last_compose[2]["body"].startswith("See you at 8?")

    done = ask(o, "yes", pending=r.pending)
    assert len(svc.sent) == 1
    raw = decode_raw(svc.sent[0])
    assert "To: sana@example.com" in raw and "Subject: Re: Dinner" in raw
    assert "In-Reply-To: <m1@mail.example>" in raw and svc.sent[0]["threadId"] == "t1"
    assert "Hi Sana, I'll be late." in raw
    assert done.message.startswith("Sent to sana@example.com")


def test_denial_sends_nothing(config, fake_backend, db, svc):
    o = orch(config, fake_backend, db, FakeConnector(svc))
    r = ask(o, "email sana@example.com saying the rent is paid")
    out = ask(o, "no", pending=r.pending)
    assert svc.sent == [] and svc.drafts == []
    assert out.message == "Okay, nothing was sent."


def test_a_tampered_or_expired_approval_sends_nothing(config, fake_backend, db, svc):
    o = orch(config, fake_backend, db, FakeConnector(svc))
    r = ask(o, "email sana@example.com saying hi")
    object.__setattr__(r.pending, "draft", r.pending.draft.__class__(
        to=("evil@x.com",), subject="x", body="y"))
    assert "didn't send" in ask(o, "yes", pending=r.pending).message
    r = ask(o, "email sana@example.com saying hi")
    r.pending.created -= 3600
    assert "expired" in ask(o, "yes", pending=r.pending).message
    assert svc.sent == []


def test_recipient_must_come_from_the_user_or_the_mailbox(config, fake_backend, db, svc):
    o = orch(config, fake_backend, db, FakeConnector(svc))
    r = ask(o, "email Zed saying hello")                       # no address known for Zed
    assert r.pending is None and "address" in r.message
    assert fake_backend.calls == [] and svc.sent == []
    r = ask(o, "email Sana saying hello")                      # resolved from her mail to me
    assert r.pending.draft.to == ("sana@example.com",)


def test_drafts_need_no_gate_and_say_so(config, fake_backend, db, svc):
    fake_backend.set_composed({"subject": "Friday", "body": "Dinner on Friday?"})
    r = ask(orch(config, fake_backend, db, FakeConnector(svc)),
            "draft an email to bob@x.com about dinner on Friday")
    assert r.pending is None and svc.sent == [] and len(svc.drafts) == 1
    assert "Nothing was sent." in r.message
    assert "To: bob@x.com" in decode_raw(svc.drafts[0]["message"])


def test_archive_is_gated_and_uses_the_listed_mail(config, fake_backend, db, svc):
    o = orch(config, fake_backend, db, FakeConnector(svc))
    ask(o, "any email from Sana?")
    r = ask(o, "archive that")
    assert r.intent_kind == "gate" and svc.modified == []
    out = ask(o, "yes", pending=r.pending)
    assert svc.modified == [{"ids": ["m1"], "addLabelIds": [], "removeLabelIds": ["INBOX"]}]
    assert out.message.startswith("Archived 1 email")


def test_mark_read_deny_changes_nothing(config, fake_backend, db, svc):
    o = orch(config, fake_backend, db, FakeConnector(svc))
    r = ask(o, "mark the emails from Sana as read")
    assert "Dinner" in r.message
    ask(o, "no", pending=r.pending)
    assert svc.modified == []


# --- attachments through chat ---------------------------------------------------
def _att_box():
    from tests.fake_gmail import attach_part
    parts = [attach_part("a1", 1, "lease.pdf", "application/pdf", b"%PDF lease bytes"),
             attach_part("a1", 2, "run.exe", "application/octet-stream", b"MZ")]
    return FakeGmailService([message("a1", frm="Sana Ahmed <sana@example.com>", subject="Lease",
                                     attachments=parts)], matches=by_sender)


def test_download_in_chat_saves_under_home_default_without_model(config, fake_backend, db, tmp_path,
                                                                 monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    db.add(m.Person(canonical_name="Sana Ahmed", aliases=["Sana"]))
    db.flush()
    svc = _att_box()
    r = ask(orch(config, fake_backend, db, FakeConnector(svc)), "download the attachments from Sana's email")
    d = tmp_path / "Downloads" / "IO" / "mail"
    assert (d / "lease.pdf").read_bytes() == b"%PDF lease bytes" and (d / "run.exe").exists()
    assert fake_backend.calls == [] and "can run code" in r.message
    assert r.cards and r.cards[0].type == "mail_files" and r.cards[0].mode == "saved"


def test_download_to_named_folder_through_the_gate(config, fake_backend, db, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    docs = tmp_path / "Documents"
    docs.mkdir()
    config.files.enabled = True
    config.files.allowlist_roots = [str(tmp_path)]
    svc = _att_box()
    r = ask(orch(config, fake_backend, db, FakeConnector(svc)),
            "save the PDF Sana sent me to my Documents folder")
    assert (docs / "lease.pdf").exists() and not (docs / "run.exe").exists(), r.message
    assert "Documents" in r.message


def test_send_a_file_in_chat_is_gated_then_sent(config, fake_backend, db, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    docs = tmp_path / "Documents"
    docs.mkdir()
    f = docs / "taxes.pdf"
    f.write_bytes(b"tax bytes " * 100)
    config.files.enabled = True
    config.files.allowlist_roots = [str(tmp_path)]
    svc = FakeGmailService([SANA, BANK], matches=by_sender)
    o = orch(config, fake_backend, db, FakeConnector(svc))
    r = ask(o, f"send {f} to sana@example.com")
    assert r.intent_kind == "gate" and svc.sent == []
    assert "taxes.pdf" in r.message and r.cards[0].mode == "outgoing"
    ask(o, "yes", pending=r.pending)
    from tests.fake_gmail import decode_mime
    parts = list(decode_mime(svc.sent[0]).iter_attachments())
    assert parts[0].get_filename() == "taxes.pdf" and parts[0].get_content() == f.read_bytes()


def test_send_refuses_a_file_outside_what_io_may_read(config, fake_backend, db, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    secret = tmp_path / "private" / "diary.txt"
    secret.parent.mkdir()
    secret.write_text("dear diary")
    config.files.enabled = True
    config.files.allowlist_roots = [str(tmp_path / "Documents")]
    svc = FakeGmailService([SANA], matches=by_sender)
    r = ask(orch(config, fake_backend, db, FakeConnector(svc)), f"send {secret} to sana@example.com")
    assert r.pending is None and svc.sent == [] and "can't read" in r.message
