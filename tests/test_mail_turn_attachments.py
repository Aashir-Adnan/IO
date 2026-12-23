"""Mail turns with attachments: download into a folder, and send with files
behind the Allow gate. Fake Gmail only; nothing touches the network."""
from __future__ import annotations

import hashlib
import time
from pathlib import Path

import pytest

from io_assistant.mail import attachments as att
from io_assistant.mail.client import Draft, GmailClient
from io_assistant.mail.intent import MailIntent
from io_assistant.mail.turn import MailTurn, PendingMail
from tests.fake_gmail import FakeGmailService, attach_part, decode_mime, message

PDF = b"%PDF-1.4 " + bytes(range(256)) * 20
PRIYA = "Priya Rao <priya@example.com>"


class Conn:
    def __init__(self, svc):
        self.svc = svc

    def client(self):
        return GmailClient(self.svc)


class Backend:
    def __init__(self):
        self.calls = []

    def compose_mail(self, instruction, to_name, reply_to):
        self.calls.append(instruction)
        return {"subject": "Here you go", "body": "Hi, the file is attached."}


class Files:
    def __init__(self, tmp, **named):
        self.default_dir = tmp / "Downloads" / "IO" / "mail"
        self.named, self.folders = named, {}

    def folder(self, phrase):
        p = self.folders.get(phrase.lower())
        return (p, "") if p else (None, f"I couldn't find a folder called {phrase}.")

    def file(self, phrase):
        p = self.named.get(phrase.lower())
        return (p, "") if p else (None, f"I couldn't find a file called {phrase}.")


def turn(tmp, svc, **named):
    t = MailTurn(Conn(svc), Backend())
    t.files = Files(tmp, **named)
    return t


def mailbox(*, big=False):
    parts = [attach_part("m1", 1, "invoice.pdf", "application/pdf", PDF),
             attach_part("m1", 2, "logo.png", "image/png", b"PNG", inline=True),
             attach_part("m1", 3, "setup.exe", "application/octet-stream", b"MZ")]
    if big:
        parts.append(attach_part("m1", 4, "movie.mp4", "video/mp4", b"", size=300 * 1024 * 1024))
    return FakeGmailService([message("m1", frm=PRIYA, subject="Invoice", attachments=parts, nested=True),
                             message("m2", frm="Bank <b@bank.example>", subject="Hi", body="x")])


# --- download -----------------------------------------------------------------
def test_download_saves_to_default_dir_warns_and_never_opens(tmp_path):
    svc = mailbox(big=True)
    t = turn(tmp_path, svc)
    r = t.handle(MailIntent("download", sender="Priya", all=True), "download attachments from Priya")
    d = t.files.default_dir
    assert (d / "invoice.pdf").read_bytes() == PDF
    assert (d / "setup.exe").exists() and not (d / "logo.png").exists()     # inline skipped
    assert "setup.exe" in r.message and "can run code" in r.message          # warning shown
    assert "movie.mp4" in r.message and "300.0 MB" in r.message              # refused, said so
    assert not (d / "movie.mp4").exists()
    assert svc.attachment_gets == [("m1", "att-m1-1"), ("m1", "att-m1-3")]    # never fetched the huge one
    card = r.cards[0]
    assert card["type"] == "mail_files" and card["mode"] == "saved"
    names = {i["name"]: i for i in card["items"]}
    assert names["invoice.pdf"]["saved_path"] == str(d / "invoice.pdf")
    assert names["setup.exe"]["risky"] and names["movie.mp4"]["saved_path"] is None


def test_download_to_a_named_folder_and_rename_on_clash(tmp_path):
    docs = tmp_path / "Documents"
    docs.mkdir()
    (docs / "invoice.pdf").write_bytes(b"old")
    t = turn(tmp_path, mailbox())
    t.files.folders["my documents folder"] = docs
    r = t.handle(MailIntent("download", sender="Priya", ext="pdf", dest="my documents folder"), "x")
    assert (docs / "invoice.pdf").read_bytes() == b"old"
    assert (docs / "invoice (1).pdf").read_bytes() == PDF
    assert "invoice (1).pdf" in r.message and "already had" in r.message
    assert not (docs / "setup.exe").exists()                                  # ext filter


def test_unknown_destination_folder_downloads_nothing(tmp_path):
    svc = mailbox()
    r = turn(tmp_path, svc).handle(MailIntent("download", sender="Priya", dest="the nowhere folder"), "x")
    assert "couldn't find a folder" in r.message and svc.attachment_gets == []


def test_singular_download_takes_newest_matching_email_only(tmp_path):
    svc = mailbox()
    t = turn(tmp_path, svc)
    r = t.handle(MailIntent("download", sender="Priya"), "x")
    assert "invoice.pdf" in r.message and len(svc.attachment_gets) == 2   # both files of that one email


def test_no_attachments_says_so(tmp_path):
    svc = FakeGmailService([message("m2", frm="Bank <b@bank.example>", subject="Hi", body="x")])
    r = turn(tmp_path, svc).handle(MailIntent("download", sender="Bank"), "x")
    assert "no attachments" in r.message.lower()


def test_list_attachments_gives_chips_with_download_ids_and_downloads_nothing(tmp_path):
    svc = mailbox(big=True)
    r = turn(tmp_path, svc).handle(MailIntent("attachments", sender="Priya"), "x")
    assert svc.attachment_gets == []
    c = r.cards[0]
    assert c["mode"] == "available"
    inv = next(i for i in c["items"] if i["name"] == "invoice.pdf")
    assert inv["message_id"] == "m1" and inv["attachment_id"] == "att-m1-1" and inv["size"] == len(PDF)
    assert "logo.png" not in {i["name"] for i in c["items"]}


def test_download_one_by_ids_for_the_ui_button_and_other_features(tmp_path):
    svc = mailbox()
    t = turn(tmp_path, svc)
    s = t.download_one(t._conn.client(), "m1", "att-m1-1")
    assert s.path == t.files.default_dir / "invoice.pdf" and s.path.read_bytes() == PDF


def test_gmail_failure_during_download_is_a_clear_error(tmp_path):
    svc = mailbox()
    svc.fail = RuntimeError("quota")
    r = turn(tmp_path, svc).handle(MailIntent("download", sender="Priya"), "x")
    assert r.kind == "error" and "quota" in r.message


# --- send with files --------------------------------------------------------------
def report(tmp_path, data=b"quarterly numbers\n" * 100, name="report.pdf"):
    p = tmp_path / name
    p.write_bytes(data)
    return p


def send_intent(**kw):
    return MailIntent("send_file", to="priya@example.com", files=["report.pdf"], **kw)


def test_send_file_is_gated_and_nothing_goes_out_until_allow(tmp_path):
    p = report(tmp_path)
    svc = mailbox()
    t = turn(tmp_path, svc, **{"report.pdf": p})
    r = t.handle(send_intent(), "email priya@example.com the report.pdf")
    assert r.kind == "gate" and isinstance(r.pending, PendingMail)
    assert "priya@example.com" in r.message and "report.pdf" in r.message
    assert att.human_size(p.stat().st_size) in r.message
    card = r.cards[0]
    assert card["mode"] == "outgoing" and card["items"][0]["name"] == "report.pdf"
    assert svc.sent == [] and svc.sent_media == [] and svc.drafts == []     # nothing yet
    t.resolve(r.pending, False)
    assert svc.sent == []                                                      # declined: still nothing


def test_allow_sends_exact_bytes_as_mime_attachment(tmp_path):
    p = report(tmp_path, bytes(range(256)) * 40)
    svc = mailbox()
    t = turn(tmp_path, svc, **{"report.pdf": p})
    r = t.handle(send_intent(), "email priya@example.com the report.pdf")
    out = t.resolve(r.pending, True)
    assert "Sent to priya@example.com" in out.message
    msg = decode_mime(svc.sent[0])
    assert msg["To"] == "priya@example.com"
    parts = [x for x in msg.iter_attachments()]
    assert [x.get_filename() for x in parts] == ["report.pdf"]
    assert parts[0].get_content_type() == "application/pdf"
    assert hashlib.sha256(parts[0].get_content()).digest() == hashlib.sha256(p.read_bytes()).digest()
    assert msg.get_body(("plain",)).get_content().strip()                       # has a body


def test_note_is_composed_by_the_model_without_a_note_it_is_a_template(tmp_path):
    p = report(tmp_path)
    t = turn(tmp_path, mailbox(), **{"report.pdf": p})
    r = t.handle(send_intent(), "x")
    assert t._backend.calls == [] and "report.pdf" in r.pending.draft.subject    # deterministic
    r2 = t.handle(send_intent(instruction="say thanks for waiting"), "x")
    assert t._backend.calls == ["say thanks for waiting"] and r2.pending.draft.subject == "Here you go"


def test_file_changed_after_gate_is_not_sent(tmp_path):
    p = report(tmp_path)
    svc = mailbox()
    t = turn(tmp_path, svc, **{"report.pdf": p})
    r = t.handle(send_intent(), "x")
    p.write_bytes(b"SOMETHING ELSE ENTIRELY")
    out = t.resolve(r.pending, True)
    assert out.kind == "error" and "changed" in out.message and svc.sent == []


def test_file_deleted_after_gate_is_not_sent(tmp_path):
    p = report(tmp_path)
    svc = mailbox()
    t = turn(tmp_path, svc, **{"report.pdf": p})
    r = t.handle(send_intent(), "x")
    p.unlink()
    assert t.resolve(r.pending, True).kind == "error" and svc.sent == []


def test_attachment_list_cannot_be_swapped_after_gate(tmp_path):
    p, q = report(tmp_path), report(tmp_path, b"secret", "secret.txt")
    svc = mailbox()
    t = turn(tmp_path, svc, **{"report.pdf": p})
    r = t.handle(send_intent(), "x")
    d = r.pending.draft
    r.pending.draft = Draft(to=d.to, subject=d.subject, body=d.body,
                            attachments=(*d.attachments, att.OutFile.from_path(q)))
    out = t.resolve(r.pending, True)
    assert out.kind == "error" and svc.sent == []


def test_expired_approval_does_not_send_files(tmp_path):
    p = report(tmp_path)
    svc = mailbox()
    t = turn(tmp_path, svc, **{"report.pdf": p})
    r = t.handle(send_intent(), "x")
    r.pending.created = time.monotonic() - 3600
    assert t.resolve(r.pending, True).kind == "error" and svc.sent == []


def test_too_big_refused_with_drive_hint_and_no_gate(tmp_path):
    p = tmp_path / "huge.bin"
    with open(p, "wb") as f:
        f.truncate(att.MAX_SEND_TOTAL + 1)             # sparse, no real disk use
    svc = mailbox()
    t = turn(tmp_path, svc, **{"huge.bin": p})
    r = t.handle(MailIntent("send_file", to="priya@example.com", files=["huge.bin"]), "x")
    assert r.pending is None and r.kind == "error"
    assert "25.0 MB" in r.message and "Drive" in r.message and svc.sent == []


def test_missing_file_or_unknown_recipient_never_gates(tmp_path):
    svc = mailbox()
    t = turn(tmp_path, svc)
    r = t.handle(send_intent(), "x")
    assert r.pending is None and "couldn't find a file" in r.message
    p = report(tmp_path)
    t2 = turn(tmp_path, svc, **{"report.pdf": p})
    r2 = t2.handle(MailIntent("send_file", to="Nobody", files=["report.pdf"]), "email Nobody the report.pdf")
    assert r2.pending is None and "email address" in r2.message


def test_recipient_must_be_known_not_made_up(tmp_path):
    p = report(tmp_path)
    t = turn(tmp_path, mailbox(), **{"report.pdf": p})
    r = t.handle(MailIntent("send_file", to="Priya", files=["report.pdf"]), "email Priya the report.pdf")
    assert r.kind == "gate" and r.pending.draft.to == ("priya@example.com",)


def test_two_files_and_large_message_use_media_upload(tmp_path):
    a = report(tmp_path, b"a" * 3_000_000, "a.bin")
    b = report(tmp_path, b"b" * 3_000_000, "b.bin")
    svc = mailbox()
    t = turn(tmp_path, svc, **{"a.bin": a, "b.bin": b})
    r = t.handle(MailIntent("send_file", to="priya@example.com", files=["a.bin", "b.bin"]), "x")
    t.resolve(r.pending, True)
    assert len(svc.sent_media) == 1                      # > 4 MB goes as a media upload
    msg = decode_mime({}, svc.sent_media[0])
    assert [x.get_filename() for x in msg.iter_attachments()] == ["a.bin", "b.bin"]


def test_draft_mime_roundtrip_filename_with_unicode_and_spaces(tmp_path):
    p = report(tmp_path, b"hello", "Q3 résumé (final).txt")
    f = att.OutFile.from_path(p)
    msg = decode_mime({"raw": Draft(to=("a@b.co",), subject="s", body="b", attachments=(f,)).raw()})
    part = next(msg.iter_attachments())
    assert part.get_filename() == "Q3 résumé (final).txt" and part.get_content() == "hello"
