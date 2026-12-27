"""Greetings / thanks / small talk get templated replies in IO's voice —
no route, no agent run (rules/llm-boundaries.md, deterministic first)."""
import datetime as dt

import pytest

from tests.conftest import requires_db
from io_assistant.orchestrator import Orchestrator
from io_assistant.smalltalk import smalltalk_reply

NOW = dt.datetime(2026, 12, 13, 12, 0, tzinfo=dt.timezone.utc)


@pytest.mark.parametrize("text,reply", [
    ("hi", "Hi. What do you need?"),
    ("Hello IO!", "Hi. What do you need?"),
    ("hey there", "Hi. What do you need?"),
    ("good morning", "Morning. What do you need?"),
    ("thanks!", "You're welcome."),
    ("thank you so much", "You're welcome."),
    ("how are you?", "Good, thanks. What do you need?"),
    ("how's it going", "Good, thanks. What do you need?"),
    ("bye", "Bye."),
    ("good night", "Good night."),
    ("say hello", "Hello."),
    ("Say hello.", "Hello."),
    ("say hi", "Hello."),
    ("please say hello to me", "Hello."),
    ("greet me", "Hello."),
    ("Hey IO,", "Hi. What do you need?"),
    ("heya", "Hi. What do you need?"),
    ("greetings", "Hi. What do you need?"),
    ("good day", "Hi. What do you need?"),
    ("hullo there", "Hi. What do you need?"),
    ("who are you?", "I'm IO, your assistant. I remember things for you and work on your files."),
])
def test_templates(text, reply):
    assert smalltalk_reply(text) == reply


@pytest.mark.parametrize("text", [
    "hi, remind me to call mum tomorrow",
    "thanks, what's on today?",
    "how are you going to remember my passport number",
    "hello world.txt in my documents",
    "what's in my Downloads folder?",
    "say hello to Dan for me",
    "say hi to mum tomorrow",
    "say hello in French",
    "",
])
def test_anything_more_falls_through(text):
    assert smalltalk_reply(text) is None


@requires_db
def test_orchestrator_answers_smalltalk_without_the_model(db, config, fake_backend, monkeypatch):
    import io_assistant.orchestrator as o
    monkeypatch.setattr(o, "Embedder", lambda cfg: type("E", (), {
        "embed_one": lambda self, t: [0.0] * 768,
        "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})())
    config.agent.enabled = True
    orch = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    res = orch.handle("hi", captured_at=NOW)
    assert res.message == "Hi. What do you need?"
    assert res.intent_kind == "answer"
    assert fake_backend.calls == []
