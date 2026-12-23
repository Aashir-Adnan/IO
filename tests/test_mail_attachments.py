"""Attachments from mail (download) — against the fake Gmail service, no network."""
from __future__ import annotations

import hashlib
import os
import stat

import pytest

from io_assistant.mail import attachments as att
from io_assistant.mail.client import GmailClient
from tests.fake_gmail import FakeGmailService, attach_part, message

PDF = b"%PDF-1.4 fake pdf bytes " * 50
PNG = b"\x89PNG\r\n" + bytes(range(256))


def svc_with(*parts, nested=False, **kw):
    return FakeGmailService([message("m1", frm="Priya <priya@example.com>", subject="Invoice",
                                     attachments=list(parts), nested=nested, **kw)])


def test_list_skips_inline_images_and_walks_nested_multipart():
    s = svc_with(attach_part("m1", 1, "invoice.pdf", "application/pdf", PDF),
                 attach_part("m1", 2, "logo.png", "image/png", PNG, inline=True),
                 attach_part("m1", 3, "notes.txt", "text/plain", b"hi", embedded=True),
                 nested=True)
    infos = GmailClient(s).attachments("m1")
    assert [(a.filename, a.size, a.inline) for a in infos] == [
        ("invoice.pdf", len(PDF), False), ("logo.png", len(PNG), True), ("notes.txt", 2, False)]
    assert [a.filename for a in att.real(infos)] == ["invoice.pdf", "notes.txt"]


def test_fetch_saves_exact_bytes_base64url(tmp_path):
    data = bytes(range(256)) * 3        # includes bytes that differ in base64 vs base64url
    s = svc_with(attach_part("m1", 1, "blob.bin", "application/octet-stream", data))
    out = att.fetch_attachment(GmailClient(s), "m1", "att-m1-1", tmp_path)
    assert out.path == tmp_path / "blob.bin" and out.path.read_bytes() == data
    assert hashlib.sha256(out.path.read_bytes()).digest() == hashlib.sha256(data).digest()
    assert not out.renamed and out.risky is None


def test_embedded_small_attachment_needs_no_second_call(tmp_path):
    s = svc_with(attach_part("m1", 1, "n.txt", "text/plain", b"hello", embedded=True))
    out = att.fetch_attachment(GmailClient(s), "m1", "", tmp_path, filename="n.txt")
    assert out.path.read_bytes() == b"hello" and s.attachment_gets == []


def test_never_overwrites_renames_clearly(tmp_path):
    (tmp_path / "invoice.pdf").write_bytes(b"MINE")
    s = svc_with(attach_part("m1", 1, "invoice.pdf", "application/pdf", PDF))
    c = GmailClient(s)
    a = att.fetch_attachment(c, "m1", "att-m1-1", tmp_path)
    b = att.fetch_attachment(c, "m1", "att-m1-1", tmp_path)
    assert (tmp_path / "invoice.pdf").read_bytes() == b"MINE"
    assert a.path.name == "invoice (1).pdf" and a.renamed
    assert b.path.name == "invoice (2).pdf" and b.path.read_bytes() == PDF


def test_hostile_filenames_cannot_escape_the_folder(tmp_path):
    dest = tmp_path / "mail"
    dest.mkdir()
    for evil in ("../../etc/passwd", "..\\..\\x.txt", "/abs/path/x.txt", ".bashrc", "a\x00b\nc.txt"):
        s = svc_with(attach_part("m1", 1, evil, "text/plain", b"x"))
        out = att.fetch_attachment(GmailClient(s), "m1", "att-m1-1", dest, filename=evil)
        assert out.path.parent == dest
        assert out.path.name and not out.path.name.startswith(".") and "\n" not in out.path.name
    assert not (tmp_path / "x.txt").exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["mail"]


def test_saved_file_is_not_executable(tmp_path):
    s = svc_with(attach_part("m1", 1, "run.sh", "text/x-sh", b"#!/bin/sh\n"))
    out = att.fetch_attachment(GmailClient(s), "m1", "att-m1-1", tmp_path)
    assert not (os.stat(out.path).st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))


@pytest.mark.parametrize("name", ["setup.exe", "x.SCR", "run.bat", "a.js", "b.vbs", "c.jar",
                                  "invoice.pdf.exe", "d.ps1", "e.lnk", "f.docm"])
def test_risky_extensions_warn_but_still_save_without_opening(tmp_path, name):
    s = svc_with(attach_part("m1", 1, name, "application/octet-stream", b"MZ"))
    out = att.fetch_attachment(GmailClient(s), "m1", "att-m1-1", tmp_path)
    assert out.path.exists() and out.risky and "don't open" in out.risky.lower()


def test_ordinary_files_are_not_flagged():
    for n in ("a.pdf", "b.png", "c.docx", "d.txt", "e.csv"):
        assert att.risk(n) is None


def test_huge_attachment_refused_before_download(tmp_path):
    s = svc_with(attach_part("m1", 1, "movie.mp4", "video/mp4", b"", size=200 * 1024 * 1024))
    with pytest.raises(att.TooLarge) as e:
        att.fetch_attachment(GmailClient(s), "m1", "att-m1-1", tmp_path)
    assert "MB" in str(e.value) and s.attachment_gets == [] and not list(tmp_path.iterdir())


def test_lying_size_is_caught_after_download_and_nothing_left_behind(tmp_path):
    s = svc_with(attach_part("m1", 1, "a.bin", "application/octet-stream", b"x" * 5000, size=10))
    with pytest.raises(att.TooLarge):
        att.fetch_attachment(GmailClient(s), "m1", "att-m1-1", tmp_path, max_bytes=1000)
    assert not list(tmp_path.iterdir())


def test_large_but_allowed_file_gets_a_size_warning(tmp_path):
    s = svc_with(attach_part("m1", 1, "big.zip", "application/zip", b"z" * 3000, size=30 * 1024 * 1024))
    out = att.fetch_attachment(GmailClient(s), "m1", "att-m1-1", tmp_path, max_bytes=100 * 1024 * 1024)
    assert out.path.exists() and out.large


def test_human_size():
    assert att.human_size(0) == "0 B" and att.human_size(1536) == "1.5 KB"
    assert att.human_size(5 * 1024 * 1024) == "5.0 MB"


def test_fetch_makes_no_network_calls(tmp_path, monkeypatch):
    import socket

    def boom(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(socket.socket, "connect", boom)
    s = svc_with(attach_part("m1", 1, "a.pdf", "application/pdf", PDF))
    att.fetch_attachment(GmailClient(s), "m1", "att-m1-1", tmp_path)
