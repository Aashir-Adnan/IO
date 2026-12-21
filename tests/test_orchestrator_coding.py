"""Chat → Claude Code handoff. Routing and project lookup are deterministic:
no model call decides that a message is a handoff or which folder it means."""
import datetime as dt
import subprocess

import pytest

from tests.conftest import requires_db
from io_assistant.orchestrator import Orchestrator

NOW = dt.datetime(2026, 12, 21, 12, 0, tzinfo=dt.timezone.utc)


def _stub_embedders(monkeypatch):
    stub = type("E", (), {"embed_one": lambda self, t: [0.0] * 768,
                          "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})
    import io_assistant.orchestrator as o
    monkeypatch.setattr(o, "Embedder", lambda cfg: stub())


def _repo(p):
    p.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=p, check=True)
    return p


class FakeManager:
    """Stands in for HandoffManager (the real one is covered in
    test_coding_jobs.py); records what the orchestrator asked for."""

    def __init__(self, missing=None):
        self.started, self.cancelled, self.merged = [], [], []
        self._missing = missing
        self._job = None

    def unavailable(self):
        return self._missing

    def start(self, project, work):
        from types import SimpleNamespace as NS
        self.started.append((project, work))
        self._job = NS(id="j1", project=project, work=work, status="running",
                       wt=NS(branch="io/x", path=project),
                       snapshot=lambda: {"status": self._job.status, "step": "Reading a.py",
                                         "project": project.name, "branch": "io/x",
                                         "elapsed_s": 12.0, "files_touched": ["a.py"],
                                         "diff": {"files": 1, "insertions": 2, "deletions": 1,
                                                  "text": ""},
                                         "summary": "Fixed it."})
        self.cfg = NS(model="qwen3:4b")
        return self._job

    def latest(self):
        return self._job

    def active(self):
        return self._job if self._job and self._job.status == "running" else None

    def cancel(self, job_id):
        self.cancelled.append(job_id)
        return True

    def merge(self, job_id):
        from io_assistant.coding.gitops import MergeOutcome
        self.merged.append(job_id)
        self._job.status = "merged"
        return MergeOutcome(True, "Merged io/x into main in webshop. Not pushed.")


@pytest.fixture
def code(tmp_path, config):
    root = tmp_path / "code"
    root.mkdir()
    config.files.allowlist_roots = [str(root)]
    config.coding.enabled = True
    return root


def _orch(db, config, fake_backend, monkeypatch, mgr):
    _stub_embedders(monkeypatch)
    fake_backend.set_intent("unknown")
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    o.coding = mgr
    return o


@requires_db
def test_handoff_starts_job_without_a_model_call(db, config, fake_backend, code, monkeypatch):
    web = _repo(code / "WebShop")
    mgr = FakeManager()
    o = _orch(db, config, fake_backend, monkeypatch, mgr)
    fake_backend.calls.clear()
    res = o.handle("I want the login bug fixed done on webshop", captured_at=NOW)
    assert mgr.started == [(web, "the login bug fixed")]
    assert res.intent == "coding"
    assert [c.type for c in res.cards] == ["coding"] and res.cards[0].job_id == "j1"
    assert "Claude Code" in res.message and "io/x" in res.message
    assert fake_backend.calls == []


@requires_db
def test_strong_but_unknown_project_says_so(db, config, fake_backend, code, monkeypatch):
    mgr = FakeManager()
    o = _orch(db, config, fake_backend, monkeypatch, mgr)
    res = o.handle("have claude code add a README to nowhere-repo", captured_at=NOW)
    assert mgr.started == [] and res.intent == "coding"
    assert "nowhere-repo" in res.message and "couldn't find" in res.message.lower()


@requires_db
def test_weak_shape_with_no_repo_falls_through(db, config, fake_backend, code, monkeypatch):
    mgr = FakeManager()
    o = _orch(db, config, fake_backend, monkeypatch, mgr)
    res = o.handle("I want the dishes done on Monday", captured_at=NOW)
    assert mgr.started == [] and res.intent != "coding"


@requires_db
def test_ambiguous_asks_which_then_starts(db, config, fake_backend, code, monkeypatch):
    a = _repo(code / "a" / "blog")
    b = _repo(code / "b" / "blog")
    mgr = FakeManager()
    o = _orch(db, config, fake_backend, monkeypatch, mgr)
    res = o.handle("have claude fix the footer in blog", captured_at=NOW)
    assert res.intent_kind == "gate" and res.pending is not None
    assert f"1. {a}" in res.message and f"2. {b}" in res.message
    res2 = o.handle("2", pending=res.pending, captured_at=NOW)
    assert mgr.started == [(b, "fix the footer")]
    assert res2.cards and res2.cards[0].type == "coding"


@requires_db
def test_ambiguous_other_reply_starts_nothing(db, config, fake_backend, code, monkeypatch):
    _repo(code / "a" / "blog")
    _repo(code / "b" / "blog")
    mgr = FakeManager()
    o = _orch(db, config, fake_backend, monkeypatch, mgr)
    res = o.handle("have claude fix the footer in blog", captured_at=NOW)
    o.handle("never mind", pending=res.pending, captured_at=NOW)
    assert mgr.started == []


@requires_db
def test_io_checkout_is_never_a_project(db, config, fake_backend, tmp_path, monkeypatch):
    import io_assistant
    from pathlib import Path
    checkout = Path(io_assistant.__file__).resolve().parent.parent
    config.files.allowlist_roots = [str(checkout.parent)]
    config.coding.enabled = True
    mgr = FakeManager()
    o = _orch(db, config, fake_backend, monkeypatch, mgr)
    o.handle(f"have claude fix a bug in {checkout.name}", captured_at=NOW)
    assert all(p != checkout for p, _ in mgr.started)


@requires_db
def test_claude_missing_says_how_to_install(db, config, fake_backend, code, monkeypatch):
    _repo(code / "webshop")
    mgr = FakeManager(missing="Claude Code isn't installed. Install it with …")
    o = _orch(db, config, fake_backend, monkeypatch, mgr)
    res = o.handle("have claude fix the cart in webshop", captured_at=NOW)
    assert mgr.started == [] and "install" in res.message.lower()


@requires_db
def test_cancel_and_status(db, config, fake_backend, code, monkeypatch):
    _repo(code / "webshop")
    mgr = FakeManager()
    o = _orch(db, config, fake_backend, monkeypatch, mgr)
    o.handle("have claude fix the cart in webshop", captured_at=NOW)
    st = o.handle("how's the coding going?", captured_at=NOW)
    assert "Reading a.py" in st.message and st.cards[0].type == "coding"
    res = o.handle("cancel it", captured_at=NOW)
    assert mgr.cancelled == ["j1"] and "stop" in res.message.lower()


@requires_db
def test_merge_needs_confirmation(db, config, fake_backend, code, monkeypatch):
    _repo(code / "webshop")
    mgr = FakeManager()
    o = _orch(db, config, fake_backend, monkeypatch, mgr)
    o.handle("have claude fix the cart in webshop", captured_at=NOW)
    mgr._job.status = "done"
    gate = o.handle("merge it", captured_at=NOW)
    assert gate.intent_kind == "gate" and gate.gate_kind == "merge"
    assert mgr.merged == [] and "io/x" in gate.message and "push" in gate.message.lower()
    no = o.handle("no", pending=gate.pending, captured_at=NOW)
    assert mgr.merged == [] and "won't" in no.message.lower()
    gate = o.handle("merge it", captured_at=NOW)
    yes = o.handle("yes", pending=gate.pending, captured_at=NOW)
    assert mgr.merged == ["j1"] and "Merged" in yes.message


@requires_db
def test_merge_it_with_no_handoff_is_not_hijacked(db, config, fake_backend, code, monkeypatch):
    mgr = FakeManager()
    o = _orch(db, config, fake_backend, monkeypatch, mgr)
    res = o.handle("cancel it", captured_at=NOW)
    assert mgr.cancelled == [] and res.intent != "coding"


@requires_db
def test_disabled_does_nothing(db, config, fake_backend, code, monkeypatch):
    _repo(code / "webshop")
    config.coding.enabled = False
    mgr = FakeManager()
    o = _orch(db, config, fake_backend, monkeypatch, mgr)
    res = o.handle("have claude fix the cart in webshop", captured_at=NOW)
    assert mgr.started == [] and res.intent != "coding"
