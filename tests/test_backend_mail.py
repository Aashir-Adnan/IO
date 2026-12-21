import pytest

from io_assistant.backend.interface import BackendParseError
from io_assistant.backend.local import LocalBackend
from io_assistant.mail.model import parse_composed
from io_assistant.prompts import load_prompt, persona
from tests.test_backend_files import _patch_chat


def test_compose_mail_is_one_json_call(config, monkeypatch):
    C = _patch_chat(monkeypatch, '{"subject": "Running late", "body": "Hi Sana,\\n\\nI\'ll be late.\\n"}')
    out = LocalBackend(config).compose_mail(
        "I'll be late", to_name="Sana Ahmed",
        reply_to={"from": "Sana Ahmed", "subject": "Dinner", "body": "See you at 8?"})
    assert out == {"subject": "Running late", "body": "Hi Sana,\n\nI'll be late."}
    sent = C.last["messages"][-1]["content"]
    assert "See you at 8?" in sent and "I'll be late" in sent
    assert C.last["format"] == "json"


def test_parse_composed_rejects_junk():
    with pytest.raises(BackendParseError):
        parse_composed("no json here")
    with pytest.raises(BackendParseError):
        parse_composed('{"subject": "x", "body": ""}')        # an empty email is not a draft
    # fenced output is tolerated; header-ish lines can't sneak into the subject
    assert parse_composed('```json\n{"subject": "a\\nBcc: x@y.z", "body": "hi"}\n```') == \
        {"subject": "a Bcc: x@y.z", "body": "hi"}


def test_summarize_mail_is_one_text_call(config, monkeypatch):
    C = _patch_chat(monkeypatch, "Sana asked about the lease renewal.")
    out = LocalBackend(config).summarize_mail(
        "summarise my unread", [{"from": "Sana", "subject": "Lease", "date": "Dec 12",
                                 "body": "Can we renew the lease?"}])
    assert out == "Sana asked about the lease renewal."
    assert "Can we renew the lease?" in C.last["messages"][-1]["content"]


def test_summaries_carry_the_persona_but_the_email_text_does_not():
    # an email is written in the user's voice, not IO's
    assert load_prompt("mail_summary.txt").startswith(persona())
    assert not load_prompt("mail_compose.txt").startswith(persona())


def test_fake_backend_records_mail_calls(fake_backend):
    fake_backend.set_composed({"subject": "S", "body": "B"})
    assert fake_backend.compose_mail("x", to_name="y", reply_to=None) == {"subject": "S", "body": "B"}
    assert fake_backend.calls == ["compose_mail"]
