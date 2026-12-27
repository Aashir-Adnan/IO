"""Live bug 2026-12-25: "Can you pull off my work folder?" was described in text
(no explorer view), and "thats the one pull it up" went to recall, which
improvised "I can't pull files" with a memory card. An open request that
resolves to one folder opens it; a follow-up about the folder IO just named
opens that folder, deterministically, with no model call and no recall."""
import datetime as dt

import pytest

from io_assistant.config import FilesConfig
from io_assistant.files.command import open_precheck
from io_assistant.orchestrator import Orchestrator
from io_assistant.resolve.dates import local_tz
from tests.conftest import requires_db

NOW = dt.datetime(2026, 12, 25, 10, 0, tzinfo=local_tz())
WORK = "Work - Granjur Technologies"
_MODEL = {"route", "decide", "plan", "agent_step", "phrase", "explain", "split", "answer_from_files"}


# ---- the open verb table (pure) ---------------------------------------------
@pytest.mark.parametrize("text", [
    "Can you pull off my work folder?",          # the user's words (an STT slip for "pull up")
    "pull off my work folder",
    "can you pull my work folder up",
    "pull the work folder up for me",
    "Can you pull up my work folder?",
    "bring my work folder up",
    "open up my work folder",
    "could you open my work folder please",
    "pull up the work folder",
    "show me my work folder",
])
def test_open_verbs_open_a_folder(text):
    cmd = open_precheck(text)
    assert cmd is not None and cmd.action == "open" and "work" in (cmd.phrase or "").lower()


@pytest.mark.parametrize("text", [
    "Is my work folder ok?",
    "Did I tell you about the work folder?",
    "what's in my work folder?",
    "remember my work folder",
    "I pulled off the motorway",
    "pull up a chair",
    "he pulled it off in the end",
    "where did I put the work folder?",
])
def test_not_an_open_request(text):
    assert open_precheck(text) is None


# ---- the conversation (real DB, fake model) ---------------------------------
@pytest.fixture
def world(db, config, fake_backend, monkeypatch, stub_embedder, tmp_path):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: stub_embedder)
    home = tmp_path / "_home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    docs = tmp_path / "Documents"
    (docs / WORK).mkdir(parents=True)
    (docs / WORK / "plan.txt").write_text("q1 plan\n")
    (docs / "Granjur").mkdir()
    config.files = FilesConfig(enabled=True, allowlist_roots=[str(docs)],
                               thumbs_dir=str(tmp_path / "thumbs"))
    # if anything does reach the model, it is the live mistake: a recall
    fake_backend.set_intent("query")
    fake_backend.set_plan({"subqueries": [{"target_type": "record"}], "answer_shape": "text"})
    fake_backend.set_answer("I can't pull files from your system.")
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    o._embedder = stub_embedder
    return o, fake_backend, docs


def _opened(res, name):
    return (res.intent_kind == "gallery" and any(c.type == "gallery" for c in res.cards)
            and name in res.message)


def _no_memory(res):
    return not any(c.type == "sources" for c in res.cards)


@requires_db
def test_the_users_two_turns_open_the_folder(world):
    o, be, _ = world
    first = o.handle("Can you pull off my work folder?", captured_at=NOW)
    assert _opened(first, WORK) and _no_memory(first)
    be.calls.clear()
    again = o.handle("thats the one pull it up", captured_at=NOW, ask=first.ask)
    assert _opened(again, WORK) and _no_memory(again)
    assert not _MODEL & set(be.calls)


@pytest.mark.parametrize("follow", [
    "that's the one",
    "that's the one, pull it up",
    "pull it up",
    "open it",
    "open that",
    "open that one",
    "yes",
    "yes open it",
    "that one",
    "yep, that's it",
    "bring it up",
    "show it to me",
    "go ahead and open it",
    "pull that up",
])
@requires_db
def test_a_follow_up_opens_the_folder_io_named(world, follow):
    o, be, docs = world
    # IO names a folder it could not match exactly: the closest one
    named = o.handle("open my granjor folder", captured_at=NOW)
    assert "Granjur" in named.message
    be.calls.clear()
    res = o.handle(follow, captured_at=NOW, ask=named.ask)
    assert _opened(res, "Granjur") and _no_memory(res)
    assert not _MODEL & set(be.calls)


@requires_db
def test_a_miss_says_where_it_looked_and_offers_more(world):
    o, _, docs = world
    res = o.handle("open my tax returns folder", captured_at=NOW)
    assert "Documents" in res.message                 # where it looked
    assert "add" in res.message.lower()               # how to widen the search
    assert _no_memory(res)


@pytest.mark.parametrize("text", [
    "Is my work folder ok?",
    "Did I tell you about the work folder?",
    "What is my fiance's name?",
])
@requires_db
def test_after_a_folder_turn_other_questions_open_nothing(world, text):
    o, be, _ = world
    first = o.handle("pull up my work folder", captured_at=NOW)
    assert _opened(first, WORK)
    res = o.handle(text, captured_at=NOW, ask=first.ask)
    assert not any(c.type == "gallery" for c in res.cards)


@pytest.mark.parametrize("text", ["pull it up", "open it", "thats the one pull it up"])
@requires_db
def test_an_open_follow_up_with_nothing_named_never_recalls(world, text):
    o, be, _ = world
    res = o.handle(text, captured_at=NOW)
    assert _no_memory(res) and res.intent != "query"
    assert "phrase" not in be.calls
