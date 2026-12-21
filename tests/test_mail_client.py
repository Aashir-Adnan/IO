import datetime as dt

from io_assistant.mail.client import Draft, GmailClient, MailQuery, body_text, build_query
from tests.fake_gmail import FakeGmailService, decode_raw, message


def test_build_query_from_fields():
    q = MailQuery(sender="Sana Ahmed", words=["lease"], unread=True,
                  after=dt.date(2026, 12, 7), before=dt.date(2026, 12, 14))
    assert build_query(q) == 'from:"Sana Ahmed" lease is:unread after:2026/12/07 before:2026/12/14'
    assert build_query(MailQuery(sender="bank@x.com", important=True)) == \
        "from:bank@x.com (is:important OR is:starred)"


def test_build_query_strips_operators_from_user_words():
    # quotes / parens / colons can't smuggle extra search operators in
    q = build_query(MailQuery(sender='x" OR from:(boss', words=["in:trash"]))
    assert ":" not in q.replace("from:", "", 1) and "(" not in q
    assert q.startswith('from:"x OR from boss"')


def test_search_reads_metadata_only():
    svc = FakeGmailService([message("m1", frm="Sana Ahmed <Sana@Example.com>", subject="Lease")])
    out = GmailClient(svc).search(MailQuery(sender="Sana"), n=5)
    assert svc.queries == ["from:Sana"]
    assert svc.get_formats == ["metadata"]
    m = out[0]
    assert (m.who, m.sender_addr, m.subject, m.unread) == ("Sana Ahmed", "sana@example.com", "Lease", True)
    assert m.message_id == "<m1@mail.example>"


def test_body_prefers_plain_text_and_strips_html():
    svc = FakeGmailService([message("m1", frm="a@b.c", body="Hello there")])
    assert GmailClient(svc).body("m1") == "Hello there"
    assert svc.get_formats == ["full"]
    html = message("m2", frm="a@b.c", html="<p>Hi&nbsp;<b>you</b></p><script>x()</script>")
    assert body_text(html["payload"]).replace("\xa0", " ") == "Hi you"


def test_draft_mime_and_threading():
    d = Draft(to=("sana@example.com",), subject="Re: Lease", body="Running late.",
              thread_id="t1", in_reply_to="<m1@mail.example>")
    svc = FakeGmailService()
    GmailClient(svc).send(d)
    sent = svc.sent[0]
    assert sent["threadId"] == "t1"
    raw = decode_raw(sent)
    assert "To: sana@example.com" in raw and "Subject: Re: Lease" in raw
    assert "In-Reply-To: <m1@mail.example>" in raw and "Running late." in raw
    assert d.digest() == Draft(**d.__dict__).digest()
    assert d.digest() != Draft(to=d.to, subject=d.subject, body="Changed").digest()


def test_modify_and_draft_calls():
    svc = FakeGmailService()
    c = GmailClient(svc)
    c.modify(["a", "b"], remove=["UNREAD"])
    c.modify([])                                   # nothing to do → no call
    assert svc.modified == [{"ids": ["a", "b"], "addLabelIds": [], "removeLabelIds": ["UNREAD"]}]
    c.create_draft(Draft(to=("x@y.z",), subject="s", body="b"))
    assert svc.sent == [] and len(svc.drafts) == 1
