"""'What's in my Downloads folder?' is a directory listing — Python does it
directly (same reach rules as the agent's list_dir), no route, no agent run
(rules/llm-boundaries.md, deterministic first)."""
import datetime as dt

import pytest

from tests.conftest import requires_db
from io_assistant.files.listing import listing_folder_phrase
from io_assistant.orchestrator import Orchestrator

NOW = dt.datetime(2026, 12, 13, 12, 0, tzinfo=dt.timezone.utc)


@pytest.mark.parametrize("text,phrase", [
    ("what's in my Downloads folder?", "Downloads"),
    ("What is inside my documents", "documents"),
    ("list the files in ~/Documents/Taxes", "~/Documents/Taxes"),
    ("show me the files in my Taxes folder", "Taxes"),
    ("list my taxes folder", "taxes"),
    ("what files are in Downloads?", "Downloads"),
])
def test_phrase(text, phrase):
    assert listing_folder_phrase(text) == phrase


@pytest.mark.parametrize("text", [
    "what's on this week?",
    "what's in my lease about pets?",
    "what do I need to do today?",
    "open my Taxes folder",
    "what's in the news",
])
def test_not_a_listing(text):
    assert listing_folder_phrase(text) is None


@pytest.fixture
def docs(tmp_path, config, monkeypatch):
    import io_assistant.orchestrator as o
    monkeypatch.setattr(o, "Embedder", lambda cfg: type("E", (), {
        "embed_one": lambda self, t: [0.0] * 768,
        "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})())
    d = tmp_path / "Documents"
    (d / "Taxes").mkdir(parents=True)
    (d / "Taxes" / "2025.pdf").write_bytes(b"x" * 2048)
    (d / "todo.md").write_text("- milk\n")
    config.files.enabled = True
    config.files.allowlist_roots = [str(d)]
    config.agent.enabled = True
    return d


@requires_db
def test_lists_a_root_without_the_model(db, config, fake_backend, docs):
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    res = o.handle("what's in my Documents folder?", captured_at=NOW)
    assert fake_backend.calls == []
    assert res.message.startswith("Your Documents folder has 1 folder and 1 file:")
    assert "- Taxes/" in res.message and "- todo.md" in res.message


@requires_db
def test_lists_a_subfolder_by_name(db, config, fake_backend, docs):
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    res = o.handle("what's in my Taxes folder?", captured_at=NOW)
    assert fake_backend.calls == []
    assert "- 2025.pdf (2 KB)" in res.message


@requires_db
def test_unknown_folder_falls_through_to_the_model(db, config, fake_backend, docs):
    fake_backend.set_intent("query")
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    o.handle("what's in my shopping list?", captured_at=NOW)
    assert "route" in fake_backend.calls
