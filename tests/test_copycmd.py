"""Chat phrasings for copy: parsed by regex, names resolved by Python."""
from __future__ import annotations

import pytest

from io_assistant.files.copycmd import CopyAsk, parse_copy


@pytest.mark.parametrize("text,src,dst", [
    ("copy my Photos folder to Backup", "Photos", "Backup"),
    ("Copy the Photos folder into my Backup folder.", "Photos", "Backup"),
    ("can you copy report.pdf to my Desktop?", "report.pdf", "Desktop"),
    ("please copy ~/Documents/Photos to /mnt/usb/backup", "~/Documents/Photos", "/mnt/usb/backup"),
    ("put a copy of my invoices folder in Backup", "invoices", "Backup"),
    ("make a copy of notes.md in Archive", "notes.md", "Archive"),
    ("copy the Photos folder in Documents to Backup", "Photos folder in Documents", "Backup"),
    ("copy Trip to Rome to Backup", "Trip to Rome", "Backup"),
    ("duplicate my Photos folder", "Photos", None),
    ("make a copy of report.pdf", "report.pdf", None),
    ("duplicate report.pdf please", "report.pdf", None),
    ("could you duplicate the budget file", "budget", None),
])
def test_phrasings(text, src, dst):
    ask = parse_copy(text)
    assert ask == CopyAsk(src, dst), ask


@pytest.mark.parametrize("text", [
    "copy that", "I need to copy and paste this", "what is a copy editor",
    "how do I copy a folder in linux", "copy editing tips for my blog",
    "tell Sam to copy me on the email", "copy to clipboard", "my copy of the lease is lost",
])
def test_not_a_copy_command(text):
    assert parse_copy(text) is None
