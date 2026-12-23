"""A how-to question is explained, never sent into the file agent and never
met with a flat refusal. Deterministic precheck -> one `explain` call; a
no-tool agent run that ends in a canned refusal falls through to it too."""
import datetime as dt

from tests.conftest import requires_db
from tests.test_orchestrator_agent import _orch, docs, call  # noqa: F401
from io_assistant.agent.types import AgentTurn
from io_assistant.orchestrator import _howto_question

NOW = dt.datetime(2026, 12, 13, 12, 0, tzinfo=dt.timezone.utc)
REFUSAL = ("I cannot set a shutdown timer on Arch Linux because it requires "
           "system-level configuration via systemd or similar tools, which are "
           "not accessible through file operations or standard tools. The task "
           "cannot be completed as requested.")


def test_howto_detector():
    for t in ["how do i set a shutdown timer on arch",
              "how do I do it, whats the command",
              "how do I list open ports",
              "How can I check disk usage?", "what's the command to cancel it"]:
        assert _howto_question(t), t
    for t in ["find my lease", "how many tasks do I have", "how do I find my lease file",
              "what does my lease say", "remind me to call mum"]:
        assert not _howto_question(t), t


@requires_db
def test_pasted_conversation_is_explained(db, config, fake_backend, docs, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch)
    fake_backend.set_agent_turns([AgentTurn(REFUSAL, [])] * 4)
    fake_backend.set_explain("Run `shutdown -h +60`; `shutdown -c` cancels it.")
    r1 = o.handle("how do i set a shutdown timer on arch", captured_at=NOW)
    assert "cannot be completed" not in r1.message
    assert "shutdown -h +60" in r1.message
    r2 = o.handle("how do I do it, whats the command", captured_at=NOW,
                  history="User: how do i set a shutdown timer on arch\nIO: ...")
    assert "shutdown -h +60" in r2.message
    assert "agent_step" not in fake_backend.calls
    assert "shutdown timer" in fake_backend.last_explain_context


@requires_db
def test_second_howto(db, config, fake_backend, docs, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch)
    fake_backend.set_explain("`ss -tulpn` lists listening ports.")
    r = o.handle("how do I list open ports", captured_at=NOW)
    assert "ss -tulpn" in r.message and "agent_step" not in fake_backend.calls


@requires_db
def test_agent_refusal_without_tools_falls_through(db, config, fake_backend, docs, monkeypatch):
    """Not phrased as a how-to, so it reaches the agent; the no-op refusal
    is replaced by an explanation."""
    o = _orch(db, config, fake_backend, monkeypatch)
    fake_backend.set_agent_turns([AgentTurn(REFUSAL, [])])
    fake_backend.set_explain("Use `shutdown -h +60`.")
    r = o.handle("shutdown timer for arch please, one hour", captured_at=NOW)
    assert r.message == "Use `shutdown -h +60`."


@requires_db
def test_file_task_still_uses_the_agent(db, config, fake_backend, docs, monkeypatch):
    (docs / "lease.txt").write_text("Rent is 900.\n")
    o = _orch(db, config, fake_backend, monkeypatch)
    fake_backend.set_agent_turns([
        AgentTurn("", [call("grep", pattern="lease", path=str(docs))]),
        AgentTurn("Your lease is lease.txt.", [])])
    r = o.handle("find my lease", captured_at=NOW)
    assert "lease.txt" in r.message and "explain" not in fake_backend.calls
