import pytest

from io_assistant.widgets.mail_filter import noise_reason


def h(frm, subject="Hello", **extra):
    d = {"from": frm, "subject": subject}
    d.update({k.replace("_", "-"): v for k, v in extra.items()})
    return d


@pytest.mark.parametrize("headers", [
    h("Sana Ahmed <sana@gmail.com>", "Dinner Friday?"),
    h("Marjo Virtanen <marjo@s3.example>", "Following up on the role"),
    h("Landlord <ali@rentals.example>", "Lease renewal"),
])
def test_people_writing_to_you_are_kept(headers):
    assert noise_reason(headers, starred=False) is None


@pytest.mark.parametrize("headers,reason", [
    (h("Shop <deals@shop.example>", list_unsubscribe="<mailto:u@shop.example>"), "bulk"),
    (h("Club <club@lists.example>", list_id="<club.lists.example>"), "bulk"),
    (h("X <x@y.example>", precedence="bulk"), "bulk"),
    (h("Bot <bot@y.example>", auto_submitted="auto-generated"), "bulk"),
    (h("GitHub <noreply@github.com>"), "automated"),
    (h("Bank <do-not-reply@bank.example>"), "automated"),
    (h("Acme <notifications@acme.example>"), "automated"),
    (h("Acme Careers <careers@acme.example>", "Interview availability"), "job"),
    (h("Acme <acme@greenhouse.io>"), "job"),
    (h("LinkedIn <jobs-listings@linkedin.com>"), "job"),
    (h("Jane at Acme <jane@acme.example>", "Thank you for applying to Acme!"), "job"),
    (h("Jane <jane@acme.example>", "Your application for Data Analyst"), "job"),
    (h("Jane <jane@acme.example>", "Update on your application"), "job"),
    (h("Siemens P&O <talentacquisition@siemens.example>", "Hello"), "job"),
    (h("Siemens <people@siemens.example>", "An update on your recent Siemens application"), "job"),
    (h("Apreciado (via Firebase) <firebase-noreply@google.com>", "Build ready"), "automated"),
])
def test_bulk_automated_and_job_mail_is_dropped(headers, reason):
    assert noise_reason(headers, starred=False) == reason


def test_starred_always_counts():
    assert noise_reason(h("GitHub <noreply@github.com>", list_unsubscribe="x"), starred=True) is None


def test_auto_submitted_no_is_a_person():
    assert noise_reason(h("Sana <sana@gmail.com>", auto_submitted="no"), starred=False) is None
