import datetime as dt

import pytest

from io_assistant.mail.intent import parse
from io_assistant.mail.recipients import addresses_in, check

TODAY = dt.date(2026, 12, 13)        # a Sunday
PEOPLE = [("Sana Ahmed", ["Sana"]), ("Mom", ["Ammi"])]


def p(text):
    return parse(text, TODAY, PEOPLE)


@pytest.mark.parametrize("text", [
    "any email from Sana?", "Any emails from sana today", "did I get mail from the bank",
    "show my unread emails", "check my inbox", "do I have new mail",
])
def test_list_questions(text):
    assert p(text).action == "list"


def test_list_fields():
    i = p("any unread emails from Sana this week?")
    assert (i.action, i.sender, i.unread) == ("list", "Sana Ahmed", True)
    assert (i.after, i.before) == (dt.date(2026, 12, 7), dt.date(2026, 12, 14))
    i = p("emails from ammi about the wedding today")
    assert i.sender == "Mom" and i.topic == ["the wedding"]
    assert (i.after, i.before) == (TODAY, dt.date(2026, 12, 14))
    assert p("any email from bills@bank.example?").sender == "bills@bank.example"
    assert p("mail from Zed yesterday").sender == "Zed"           # not a known person: as typed
    assert p("emails in the last 3 days").after == dt.date(2026, 12, 10)


def test_summaries_and_about():
    i = p("summarise my unread emails")
    assert (i.action, i.unread) == ("summarize", True)
    i = p("what did Sana say about the lease in her email?")
    assert (i.action, i.sender, i.topic) == ("ask", "Sana Ahmed", ["the lease"])
    assert p("what did Sana email me about").action == "ask"


@pytest.mark.parametrize("text,sender,topic", [
    ("What was the last email update from Marjo from S3 regarding my employment", "Marjo", ["my employment"]),
    ("when is the dentist appointment in my email", None, []),
    ("has the bank emailed about my card?", "bank", ["my card"]),
    ("tell me what the landlord's last email said", None, []),
])
def test_mail_questions_go_to_the_question_loop(text, sender, topic):
    i = p(text)
    assert i.action == "ask" and i.topic == topic
    if sender:
        assert sender.lower() in (i.sender or "").lower()


def test_listing_stays_a_list():
    for t in ("any email from Sana?", "did I get mail from the bank", "show my unread emails"):
        assert p(t).action == "list"


def test_writes():
    i = p("reply to Sana saying I'll be late")
    assert (i.action, i.sender, i.instruction) == ("reply", "Sana Ahmed", "I'll be late")
    i = p("draft an email to bob@x.com about Friday's dinner")
    assert (i.action, i.to, i.instruction) == ("draft", "bob@x.com", "Friday's dinner")
    i = p("email Sana saying the rent is paid")
    assert (i.action, i.to) == ("send", "Sana Ahmed")
    assert p("send an email to Mom that I landed").action == "send"
    assert p("write to ammi saying hi").action == "draft"


def test_inbox_changes():
    i = p("archive the emails from Sana")
    assert (i.action, i.sender, i.that) == ("archive", "Sana Ahmed", False)
    assert p("archive those").that is True
    i = p("mark them as read")
    assert (i.action, i.that) == ("mark_read", True)
    assert p("mark the mail from the bank read").sender == "the bank"


@pytest.mark.parametrize("text", [
    "remind me to email Sana tomorrow", "I had lunch with Sana", "what did Sana say about the lease",
    "what's the news", "archive the project folder", "mark the task done", "email",
    "my mother emailed me a recipe yesterday",
])
def test_not_mail(text):
    assert p(text) is None


def test_recipient_checks():
    assert addresses_in("mail a@b.co and C.D@e-f.org") == {"a@b.co", "c.d@e-f.org"}
    allowed = {"sana@example.com"}
    assert check(("sana@example.com",), allowed) is None
    assert "isn't" in check(("evil@x.com",), allowed)                # not offered by the user or the mailbox
    assert check(("bad address",), {"bad address"}) is not None      # malformed
    assert check(("a@b.co\nBcc: x@y.z",), {"a@b.co\nbcc: x@y.z"}) is not None   # header injection
    many = tuple(f"p{i}@x.com" for i in range(6))
    assert "at most" in check(many, set(many))
    assert check((), allowed) is not None


# --- attachments ---------------------------------------------------------------
def _p(text, people=()):
    return parse(text, dt.date(2026, 12, 23), people)



def test_download_attachment_from_person():
    i = _p("Download the attachment from Priya's email")
    assert (i.action, i.sender, i.all, i.dest) == ("download", "Priya", False, None)


def test_save_pdf_someone_sent_to_a_folder():
    i = _p("save the PDF Priya sent me to my Documents folder")
    assert (i.action, i.sender, i.ext, i.dest) == ("download", "Priya", "pdf", "my Documents folder")


def test_get_all_attachments_from_topic_emails():
    i = _p("get all attachments from the invoice emails")
    assert (i.action, i.all, i.sender, i.topic) == ("download", True, None, ["invoice"])


def test_download_attachments_plural_from_sender_into_path():
    i = _p("download attachments from sana@example.com into ~/Documents/Bills")
    assert (i.action, i.sender, i.all, i.dest) == ("download", "sana@example.com", True, "~/Documents/Bills")


def test_list_attachments():
    assert _p("what attachments did Priya send me").action == "attachments"
    assert _p("does the email from Priya have an attachment?").action == "attachments"
    assert _p("show attachments from the invoice emails").action == "attachments"


@pytest.mark.parametrize("text", [
    "download the PDF", "download the report from the website", "save the file to my Documents",
    "get the files from the folder", "download attachments", "save the attachment"])
def test_attachment_words_without_a_mail_source_are_not_mail_unless_asked(text):
    i = _p(text)
    assert i is None or i.action not in ("download", "attachments")


def test_email_person_a_file():
    i = _p("email Priya the report.pdf")
    assert (i.action, i.to, i.files, i.instruction) == ("send_file", "Priya", ["report.pdf"], "")


def test_send_file_to_person_with_a_note():
    i = _p("send invoice.pdf to Priya with a note saying thanks for waiting")
    assert (i.action, i.to, i.files, i.instruction) == ("send_file", "Priya", ["invoice.pdf"],
                                                         "thanks for waiting")


def test_send_path_to_address_and_with_a_note_alone():
    i = _p("send ~/Documents/taxes 2025.pdf to bob@example.com with a note")
    assert (i.action, i.to, i.files) == ("send_file", "bob@example.com", ["~/Documents/taxes 2025.pdf"])
    assert i.instruction


def test_email_a_file_phrase_without_extension():
    i = _p("email Priya the Q3 report saying here you go")
    assert (i.action, i.to, i.files, i.instruction) == ("send_file", "Priya", ["Q3 report"], "here you go")


def test_plain_send_and_compose_still_work_unchanged():
    assert _p("email Sana saying I'll be late").action == "send"
    assert _p("send an email to sana@example.com saying hi").action == "send"
    assert _p("send me the notes") is None


import pytest as _pytest


@_pytest.mark.parametrize("t", ["How do I tell if an email is phishing?", "how do I write a polite email to my landlord?",
                                "how to forward an email in Outlook", "what's a good subject line for a job email",
                                "is it rude to reply to an email late?", "why do emails go to spam?",
                                "should I open an email from someone I don't know?", "tips for writing a cover email"])
def test_howto_about_email_is_not_a_mail_request(t):
    assert parse(t, TODAY, PEOPLE) is None


@_pytest.mark.parametrize("t", ["Any messages from Helen in my inbox?", "check my mail", "how many unread emails do I have in my inbox?",
                                "what's in my inbox"])
def test_mailbox_requests_still_parse(t):
    assert parse(t, TODAY, PEOPLE) is not None
