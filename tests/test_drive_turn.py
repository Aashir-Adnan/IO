"""DriveTurn end to end: real LocalPaths + real test DB + the fake Drive server.
Uploads never happen without Allow; downloads never overwrite; Drive errors are short."""
from __future__ import annotations

import pytest

from io_assistant.config import DriveConfig
from io_assistant.drive.connector import DriveConnector
from io_assistant.drive.intent import parse
from io_assistant.drive.localpaths import LocalPaths
from io_assistant.drive.turn import DriveTurn, PendingDrive
from io_assistant.files.paths import AccessGate
from tests.fake_drive import GDOC, FakeDrive
from tests.test_drive_connector import FakeAuth

from tests.conftest import requires_db

pytestmark = requires_db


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


@pytest.fixture()
def cfg(config, home):
    config.sync.client_id, config.sync.client_secret = "cid", "csecret"
    config.drive = DriveConfig(download_dir=str(home / "Downloads" / "IO"))
    return config


def make(cfg, drive, *, auth=None):
    conn = DriveConnector(cfg, auth=auth or FakeAuth(), api=drive.base, token_uri=drive.token_uri,
                          sleep=lambda s: None)
    return DriveTurn(conn)


def local(cfg, db, home):
    return LocalPaths(db, AccessGate(cfg.files), cfg.files, home=home)


def say(turn, cfg, db, home, text):
    i = parse(text)
    assert i is not None, text
    return turn.handle(i, local(cfg, db, home))


# ---- listing ----------------------------------------------------------------
def test_list_root_and_folder(cfg, db, home, drive):
    drive.folder("Finance", id="fin")
    drive.add("notes.txt", b"hello")
    drive.add("budget.xlsx", b"x" * 2048, parents=("fin",))
    t = make(cfg, drive)
    r = say(t, cfg, db, home, "what's in my Drive")
    assert "**Finance/**" in r.message and "notes.txt" in r.message
    r = say(t, cfg, db, home, "what's in my Drive folder Finance")
    assert "budget.xlsx (2.0 KB, 2026-12-01)" in r.message
    r = say(t, cfg, db, home, "what's in my Drive folder Nope")
    assert "couldn't find a Drive folder called \"Nope\"" in r.message


def test_search(cfg, db, home, drive):
    drive.add("Lease 2026.pdf", b"x")
    t = make(cfg, drive)
    assert "Lease 2026.pdf" in say(t, cfg, db, home, "find lease in my Drive").message
    assert "didn't find anything" in say(t, cfg, db, home, "find zzz in my Drive").message


# ---- downloading ----------------------------------------------------------------
def test_download_to_the_default_folder_and_remember_it(cfg, db, home, drive):
    drive.add("lease.pdf", b"%PDF")
    t = make(cfg, drive)
    r = say(t, cfg, db, home, "get lease.pdf from my Drive")
    dest = home / "Downloads" / "IO" / "lease.pdf"
    assert dest.read_bytes() == b"%PDF" and r.kind == "answer"
    assert "~/Downloads/IO" in r.message and t.last_path == dest


def test_download_to_a_named_folder_never_overwrites(cfg, db, home, drive):
    (home / "Documents").mkdir()
    (home / "Documents" / "lease.pdf").write_bytes(b"mine")
    drive.add("lease.pdf", b"theirs")
    t = make(cfg, drive)
    r = say(t, cfg, db, home, "download lease from my Drive to ~/Documents")
    assert (home / "Documents" / "lease.pdf").read_bytes() == b"mine"
    assert (home / "Documents" / "lease (2).pdf").read_bytes() == b"theirs"
    assert "already there" in r.message


def test_download_from_a_drive_folder_and_google_doc_export(cfg, db, home, drive):
    drive.folder("Finance", id="fin")
    drive.add("Budget", b"", mime=GDOC, parents=("fin",))
    drive.add("Budget", b"other")                      # same name outside the folder
    t = make(cfg, drive)
    r = say(t, cfg, db, home, "download budget from the Finance folder in my Drive")
    got = home / "Downloads" / "IO" / "Budget.docx"
    assert got.exists() and "exported" in r.message


def test_download_ambiguous_asks_for_the_full_name(cfg, db, home, drive):
    drive.add("lease-2025.pdf", b"a")
    drive.add("lease-2026.pdf", b"b")
    r = say(make(cfg, drive), cfg, db, home, "get lease from my Drive")
    assert "2 files" in r.message and "lease-2025.pdf" in r.message
    assert not (home / "Downloads").exists()


def test_download_not_found_and_bad_destination(cfg, db, home, drive):
    t = make(cfg, drive)
    assert "didn't find a file" in say(t, cfg, db, home, "get nope.pdf from my Drive").message
    drive.add("a.txt", b"x")
    r = say(t, cfg, db, home, "get a.txt from my Drive to ~/NoSuchFolder")
    assert r.kind == "error" and "isn't a folder" in r.message
    r = say(t, cfg, db, home, "get a.txt from my Drive to ~/.ssh")
    assert r.kind == "error"


def test_download_into_secret_folder_is_refused(cfg, db, home, drive):
    (home / ".ssh").mkdir()
    drive.add("a.txt", b"x")
    r = say(make(cfg, drive), cfg, db, home, "get a.txt from my Drive to ~/.ssh")
    assert r.kind == "error" and "off-limits" in r.message
    assert list((home / ".ssh").iterdir()) == []


def test_download_size_cap(cfg, db, home, drive):
    cfg.drive.max_download_mb = 0
    drive.add("big.bin", b"x" * 10)
    r = say(make(cfg, drive), cfg, db, home, "get big.bin from my Drive")
    assert r.kind == "error" and "limit" in r.message


# ---- uploading: always a gate -----------------------------------------------------
def test_upload_asks_first_and_sends_nothing(cfg, db, home, drive):
    f = home / "Documents" / "report.pdf"
    f.parent.mkdir()
    f.write_bytes(b"x" * 2048)
    t = make(cfg, drive)
    r = say(t, cfg, db, home, "upload ~/Documents/report.pdf to my Drive")
    assert r.kind == "gate" and isinstance(r.pending, PendingDrive)
    assert "report.pdf" in r.message and "2.0 KB" in r.message and "IO uploads" in r.message
    assert "never replaced" in r.message
    assert not any("upload" in p for _, p in drive.requests)      # nothing sent yet
    assert drive.token_requests == []


def test_allow_uploads_exactly_what_was_shown_into_the_io_folder(cfg, db, home, drive):
    f = home / "report.pdf"
    f.write_bytes(b"PDFDATA")
    t = make(cfg, drive)
    r = say(t, cfg, db, home, "upload ~/report.pdf to my Drive folder Taxes")
    out = t.resolve(r.pending, True)
    assert out.kind == "answer" and "Uploaded 1 file (7 B)" in out.message
    io = drive.named("IO uploads")[0]
    taxes = drive.named("Taxes", io["id"])[0]
    assert drive.named("report.pdf", taxes["id"])[0]["_content"] == b"PDFDATA"
    assert "IO uploads/Taxes" in out.message


def test_dont_allow_uploads_nothing(cfg, db, home, drive):
    (home / "a.txt").write_bytes(b"x")
    t = make(cfg, drive)
    r = say(t, cfg, db, home, "upload ~/a.txt to my Drive")
    out = t.resolve(r.pending, False)
    assert "nothing was uploaded" in out.message
    assert not any("upload" in p for _, p in drive.requests)


def test_a_file_that_changed_after_it_was_shown_is_not_uploaded(cfg, db, home, drive):
    f = home / "a.txt"
    f.write_bytes(b"one")
    t = make(cfg, drive)
    r = say(t, cfg, db, home, "upload ~/a.txt to my Drive")
    f.write_bytes(b"two!")
    out = t.resolve(r.pending, True)
    assert out.kind == "error" and "changed" in out.message
    assert not any("upload" in p for _, p in drive.requests)


def test_expired_approval_is_refused(cfg, db, home, drive):
    (home / "a.txt").write_bytes(b"x")
    t = make(cfg, drive)
    r = say(t, cfg, db, home, "upload ~/a.txt to my Drive")
    r.pending.created -= 16 * 60
    assert "expired" in t.resolve(r.pending, True).message
    assert not drive.files


def test_upload_a_folder_by_name(cfg, db, home, drive):
    inv = home / "Documents" / "invoices"
    (inv / "q1").mkdir(parents=True)
    (inv / "a.pdf").write_bytes(b"A")
    (inv / "q1" / "b.pdf").write_bytes(b"BB")
    (inv / ".env").write_bytes(b"SECRET=1")
    t = make(cfg, drive)
    r = say(t, cfg, db, home, "upload the invoices folder to my Drive")
    assert "2 files" in r.message and "Not included" in r.message and ".env" in r.message
    out = t.resolve(r.pending, True)
    assert "Uploaded 2 files" in out.message
    assert not drive.named(".env")


def test_upload_never_overwrites_a_drive_file(cfg, db, home, drive):
    io = drive.folder("IO uploads")
    drive.add("a.txt", b"old", parents=(io["id"],))
    (home / "a.txt").write_bytes(b"new")
    t = make(cfg, drive)
    out = t.resolve(say(t, cfg, db, home, "upload ~/a.txt to my Drive").pending, True)
    assert "saved as `a (2).txt`" in out.message
    assert drive.named("a.txt")[0]["_content"] == b"old"


def test_upload_refuses_secrets_and_missing_and_too_big(cfg, db, home, drive):
    (home / ".ssh").mkdir()
    (home / ".ssh" / "id_rsa").write_bytes(b"KEY")
    t = make(cfg, drive)
    r = say(t, cfg, db, home, "upload ~/.ssh/id_rsa to my Drive")
    assert r.kind == "error" and r.pending is None and "off-limits" in r.message
    r = say(t, cfg, db, home, "upload ~/nope.txt to my Drive")
    assert r.kind == "error" and "couldn't find" in r.message
    cfg.drive.max_upload_mb = 0
    (home / "big.bin").write_bytes(b"x")
    r = say(make(cfg, drive), cfg, db, home, "upload ~/big.bin to my Drive")
    assert r.kind == "error" and "limit" in r.message


def test_upload_file_by_bare_name_found_in_common_folders(cfg, db, home, drive):
    (home / "Downloads").mkdir()
    (home / "Downloads" / "scan.pdf").write_bytes(b"s")
    r = say(make(cfg, drive), cfg, db, home, "upload scan.pdf to my Drive")
    assert r.kind == "gate" and "scan.pdf" in r.message


def test_quota_error_mid_upload_is_reported_with_progress(cfg, db, home, drive):
    d = home / "set"
    d.mkdir()
    (d / "a.txt").write_bytes(b"A")
    (d / "b.txt").write_bytes(b"B")
    t = make(cfg, drive)
    r = say(t, cfg, db, home, "upload ~/set to my Drive")
    drive.storage_full = True
    out = t.resolve(r.pending, True)
    assert out.kind == "error" and "full" in out.message.lower()


def test_that_uses_the_last_downloaded_file(cfg, db, home, drive):
    drive.add("lease.pdf", b"%PDF")
    t = make(cfg, drive)
    say(t, cfg, db, home, "get lease.pdf from my Drive")
    r = say(t, cfg, db, home, "upload that to my Drive folder Backup")
    assert r.kind == "gate" and "lease.pdf" in r.message and "IO uploads/Backup" in r.message


def test_that_with_nothing_remembered_asks_which(cfg, db, home, drive):
    r = say(make(cfg, drive), cfg, db, home, "save that attachment to Drive")
    assert "Which file" in r.message


def test_propose_upload_is_the_mail_attachment_hook(cfg, db, home, drive):
    f = home / "att.pdf"
    f.write_bytes(b"zz")
    t = make(cfg, drive)
    r = t.propose_upload([f], "Mail")
    assert r.kind == "gate" and "IO uploads/Mail" in r.message
    assert t.resolve(r.pending, True).kind == "answer"
    assert drive.named("att.pdf")


# ---- availability -------------------------------------------------------------------
def test_not_connected_says_how_to_connect_and_opens_no_socket(cfg, db, home, drive):
    t = make(cfg, drive, auth=FakeAuth(token=None))
    r = say(t, cfg, db, home, "what's in my Drive")
    assert r.kind == "error" and "Connect Drive files" in r.message
    (home / "a.txt").write_bytes(b"x")
    assert t.propose_upload([home / "a.txt"]).kind == "error"
    assert drive.requests == [] and drive.token_requests == []


def test_expired_google_access_is_a_short_reconnect_message(cfg, db, home, drive):
    drive.revoke()
    r = say(make(cfg, drive), cfg, db, home, "what's in my Drive")
    assert r.kind == "error" and "Connect Drive files" in r.message and "7 days" in r.message


# ---- local-first guards ---------------------------------------------------------
def test_no_socket_at_all_until_the_user_allows_an_upload(cfg, db, home, drive, monkeypatch):
    import socket

    (home / "a.txt").write_bytes(b"x")
    t = make(cfg, drive)
    opened = []
    real = socket.socket.connect
    monkeypatch.setattr(socket.socket, "connect", lambda self, a: (opened.append(a), real(self, a))[1])
    r = say(t, cfg, db, home, "upload ~/a.txt to my Drive")        # propose: local checks only
    t.resolve(r.pending, False)                                    # declined
    assert opened == []
    t.resolve(r.pending, True)                                     # allowed: now, and only to the endpoint
    assert opened and all(a[0] == "127.0.0.1" for a in opened)


def test_requests_carry_only_the_oauth_fields_and_a_bearer(cfg, db, home, drive):
    drive.add("a.txt", b"x")
    say(make(cfg, drive), cfg, db, home, "what's in my Drive")
    assert set(drive.token_requests[0]) == {"grant_type", "refresh_token", "client_id", "client_secret"}
    assert "@" not in " ".join(p for _, p in drive.requests)       # no email / identifiers in URLs
