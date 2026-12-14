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
