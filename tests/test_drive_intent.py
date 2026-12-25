import pytest

from io_assistant.drive.intent import parse


def p(t):
    return parse(t)


@pytest.mark.parametrize("text", [
    "upload ~/Documents/report.pdf to my Drive",
    "Upload report.pdf to Google Drive.",
    "please upload report.pdf to my google drive",
    "back up report.pdf to my Drive",
    "save report.pdf to my Drive",
    "put report.pdf on my Drive",
])
def test_upload_plain(text):
    i = p(text)
    assert i.action == "upload" and i.what.endswith("report.pdf") and i.folder is None


def test_upload_to_a_named_drive_folder():
    i = p("upload the invoices folder to my Drive in Work/2026")
    assert (i.action, i.what, i.folder) == ("upload", "the invoices folder", "Work/2026")
    i = p("upload ~/a.pdf to my Drive folder Taxes")
    assert (i.what, i.folder) == ("~/a.pdf", "Taxes")
    i = p("upload ~/a.pdf to the Taxes folder in my Drive")
    assert (i.what, i.folder) == ("~/a.pdf", "Taxes")


def test_upload_that_refers_to_the_last_file():
    for t in ("save that attachment to Drive", "upload it to my Drive", "upload that to my Drive",
              "save the attachment to my Google Drive"):
        i = p(t)
        assert i.action == "upload" and i.that, t


@pytest.mark.parametrize("text,what,folder,dest", [
    ("download lease.pdf from my Drive", "lease.pdf", None, None),
    ("get lease.pdf from my Google Drive", "lease.pdf", None, None),
    ("get the lease from my Drive", "lease", None, None),
    ("fetch budget.xlsx from my Drive to ~/Documents", "budget.xlsx", None, "~/Documents"),
    ("download budget from the Finance folder in my Drive", "budget", "Finance", None),
    ("download budget from my Drive folder Finance/2026 to my Desktop folder", "budget", "Finance/2026", "my Desktop folder"),
    ("pull the tax return from Taxes in my Drive into the Documents folder", "tax return", "Taxes", "the Documents folder"),
])
def test_download(text, what, folder, dest):
    i = p(text)
    assert i.action == "download"
    assert (i.what, i.folder, i.dest) == (what, folder, dest)


@pytest.mark.parametrize("text,folder", [
    ("what's in my Drive", None),
    ("list my Drive", None),
    ("show me my Google Drive", None),
    ("what's in my Drive folder Finance", "Finance"),
    ("what's in the Finance folder in my Drive?", "Finance"),
    ("list the files in my Drive folder Work/2026", "Work/2026"),
    ("what files are in my Drive", None),
])
def test_list(text, folder):
    i = p(text)
    assert i.action == "list" and i.folder == folder


def test_search():
    i = p("find lease in my Drive")
    assert (i.action, i.what) == ("search", "lease")
    i = p("search my Drive for the tax return")
    assert (i.action, i.what) == ("search", "tax return")


@pytest.mark.parametrize("text", [
    "I need to back up my hard drive",
    "download the driver from the website",
    "upload the photo",
    "what's on my usb drive",
    "show me my external drive",
    "remind me to drive to the store",
    "copy file.txt to my D: drive",
    "email Sana the drive link",
    "what's in my Documents folder",
    "how do I set up Google Drive",
])
def test_not_drive_requests(text):
    assert p(text) is None


import pytest as _pytest


@_pytest.mark.parametrize("t", ["List my Drive files", "show me my google drive docs", "list all my gdrive files",
                                "what's my drive contents", "browse my Drive folders", "open my google drive documents"])
def test_list_own_drive_files(t):
    assert parse(t).action == "list"


@_pytest.mark.parametrize("t", ["list my hard drive files", "list my files", "show my usb drive files"])
def test_not_drive_lists(t):
    assert parse(t) is None
