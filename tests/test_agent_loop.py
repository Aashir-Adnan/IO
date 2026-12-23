"""AgentLoop driven by a scripted backend: the deterministic parts of the loop."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from io_assistant.agent.audit import AgentAudit
from io_assistant.agent.fs import FsTools
from io_assistant.agent.loop import AgentLoop
from io_assistant.agent.types import AgentTurn, ToolCall
from io_assistant.config import AgentConfig, FilesConfig
from io_assistant.db import models as m
from io_assistant.files.paths import AccessGate


class ScriptedBackend:
    """Returns the next scripted AgentTurn; records what it was shown."""

    def __init__(self, turns):
        self._turns = list(turns)
        self.seen: list[list[dict]] = []
        self.tool_names: list[list[str]] = []

    def agent_step(self, messages, tools):
        self.seen.append([dict(x) for x in messages])
        self.tool_names.append([t.name for t in tools])
        if not self._turns:
            return AgentTurn(text="out of script", tool_calls=[])
        t = self._turns.pop(0)
        if isinstance(t, Exception):
            raise t
        return t


def call(name, i="c1", **args):
    return ToolCall(id=i, name=name, args=args)


@pytest.fixture
def home(tmp_path):
    docs = tmp_path / "Documents"
    docs.mkdir()
    (docs / "lease.md").write_text("Rent is $1200.\nRenewal date: 2027-03-01\n")
    return tmp_path


def _loop(home, backend, audit=None, **cfg):
    files = FilesConfig(allowlist_roots=[str(home / "Documents")])
    tools = FsTools(AccessGate(files), files, AgentConfig(**cfg),
                    registered_keys=lambda: set(), home=home)
    return AgentLoop(backend, tools, config=AgentConfig(**cfg), audit=audit)


def test_tool_result_is_fed_back_and_final_text_is_the_answer(home):
    be = ScriptedBackend([
        AgentTurn("", [call("read_file", path="~/Documents/lease.md")]),
        AgentTurn("Your lease renews on 2027-03-01.", []),
    ])
    res = _loop(home, be).run("when does my lease renew?")
    assert res.status == "done"
    assert res.answer == "Your lease renews on 2027-03-01."
    tool_msg = be.seen[1][-1]
    assert tool_msg["role"] == "tool" and tool_msg["tool_call_id"] == "c1"
    assert "Renewal date: 2027-03-01" in tool_msg["content"]
    assert [s.name for s in res.steps] == ["read_file"] and res.steps[0].ok


def test_system_prompt_states_real_home_and_roots(home):
    be = ScriptedBackend([AgentTurn("ok", [])])
    _loop(home, be).run("hi")
    system = be.seen[0][0]
    assert system["role"] == "system"
    assert str(home) in system["content"]
    assert str(home / "Documents") in system["content"]


def test_only_read_tools_are_offered_when_writes_are_off(home):
    be = ScriptedBackend([AgentTurn("ok", [])])
    _loop(home, be, writes=False).run("hi")
    assert set(be.tool_names[0]) == {"list_dir", "glob", "grep", "read_file", "stat"}


def test_tool_errors_go_back_to_the_model_and_the_run_continues(home):
    be = ScriptedBackend([
        AgentTurn("", [call("read_file", path="/etc/passwd")]),
        AgentTurn("", [call("delete_everything", i="c2", path="~")]),
        AgentTurn("I can't read that.", []),
    ])
    res = _loop(home, be).run("read /etc/passwd")
    assert res.status == "done"
    assert "off-limits" in be.seen[1][-1]["content"]
    assert "unknown tool" in be.seen[2][-1]["content"]
    assert [s.ok for s in res.steps] == [False, False]


def test_several_calls_in_one_turn_each_get_a_result(home):
    be = ScriptedBackend([
        AgentTurn("", [call("stat", "a", path="~/Documents/lease.md"),
                       call("list_dir", "b", path="~/Documents")]),
        AgentTurn("done", []),
    ])
    _loop(home, be).run("look around")
    results = [x for x in be.seen[1] if x["role"] == "tool"]
    assert [r["tool_call_id"] for r in results] == ["a", "b"]


def test_output_is_truncated_to_the_configured_cap(home):
    (home / "Documents" / "big.txt").write_text("x" * 50_000)
    be = ScriptedBackend([
        AgentTurn("", [call("read_file", path="~/Documents/big.txt")]),
        AgentTurn("done", []),
    ])
    _loop(home, be, tool_output_chars=1000).run("read big")
    content = be.seen[1][-1]["content"]
    assert len(content) < 1200 and "truncated" in content


def test_step_budget_ends_with_a_forced_answer_and_no_tools(home):
    loops = [AgentTurn("", [call("list_dir", f"c{i}", path="~/Documents", depth=(i % 3) + 1)])
             for i in range(3)]
    be = ScriptedBackend(loops + [AgentTurn("Here's what I found so far.", [])])
    res = _loop(home, be, max_steps=3).run("explore forever")
    assert res.status == "budget"
    assert res.answer == "Here's what I found so far."
    assert be.tool_names[-1] == []                # final call offered no tools
    assert len(res.steps) == 3


def test_repeating_the_same_call_is_refused_after_twice(home):
    same = [AgentTurn("", [call("list_dir", f"c{i}", path="~/Documents")]) for i in range(3)]
    be = ScriptedBackend(same + [AgentTurn("ok", [])])
    res = _loop(home, be).run("loop")
    assert res.steps[2].ok is False
    assert "already" in be.seen[3][-1]["content"]


def test_backend_failure_ends_the_run_as_failed(home):
    be = ScriptedBackend([RuntimeError("ollama down")])
    res = _loop(home, be).run("hi")
    assert res.status == "failed" and "ollama down" in res.answer


def test_on_step_reports_progress(home):
    seen = []
    be = ScriptedBackend([AgentTurn("", [call("read_file", path="~/Documents/lease.md")]),
                          AgentTurn("ok", [])])
    files = FilesConfig(allowlist_roots=[str(home / "Documents")])
    tools = FsTools(AccessGate(files), files, AgentConfig(),
                    registered_keys=lambda: set(), home=home)
    AgentLoop(be, tools, config=AgentConfig(), on_step=seen.append).run("x")
    assert seen and seen[0].name == "read_file"


def test_old_tool_results_are_compacted_when_the_transcript_grows(home):
    (home / "Documents" / "big.txt").write_text(("y" * 100 + "\n") * 60)
    turns = [AgentTurn("", [call("read_file", f"c{i}", path="~/Documents/big.txt",
                                 offset=i + 1)]) for i in range(6)]
    be = ScriptedBackend(turns + [AgentTurn("ok", [])])
    _loop(home, be, num_ctx=4096).run("read lots")
    last = be.seen[-1]
    tool_msgs = [x for x in last if x["role"] == "tool"]
    assert "omitted" in tool_msgs[0]["content"]          # oldest compacted
    assert "y" * 100 in tool_msgs[-1]["content"]         # newest intact


def test_run_and_steps_are_audited(db, home):
    be = ScriptedBackend([AgentTurn("", [call("read_file", path="~/Documents/lease.md")]),
                          AgentTurn("Renews 2027-03-01.", [])])
    res = _loop(home, be, audit=AgentAudit(db)).run("lease?")
    db.flush()
    run = db.execute(select(m.AgentRun).where(m.AgentRun.id == res.run_id)).scalar_one()
    assert run.status == "done" and run.answer == "Renews 2027-03-01."
    steps = db.execute(select(m.AgentStep).where(m.AgentStep.run_id == run.id)).scalars().all()
    assert [s.tool for s in steps] == ["read_file"]


def test_build_agent_reaches_registered_folders_and_audits(db, tmp_path, config):
    from io_assistant.agent import build_agent
    from io_assistant.files.store import FileIndex

    proj = tmp_path / "Projects"
    proj.mkdir()
    (proj / "plan.md").write_text("ship phase 1\n")
    cfg = config.model_copy(update={"files": FilesConfig(allowlist_roots=[])})
    be = ScriptedBackend([AgentTurn("", [call("read_file", path=str(proj / "plan.md"))]),
                          AgentTurn("Ship phase 1.", [])])

    denied = build_agent(cfg, db, be).run("what's the plan?")
    assert denied.status == "paused" and denied.pending.kind == "access"   # not registered yet: one click

    FileIndex(lambda: db).register(db, proj, AccessGate(cfg.files), cfg.files)
    be = ScriptedBackend([AgentTurn("", [call("read_file", path=str(proj / "plan.md"))]),
                          AgentTurn("Ship phase 1.", [])])
    res = build_agent(cfg, db, be).run("what's the plan?")
    assert res.steps[0].ok is True and res.answer == "Ship phase 1."
    assert db.get(m.AgentRun, res.run_id).model == cfg.backend.instruct_model


def test_an_announced_action_without_a_call_gets_one_nudge(home):
    be = ScriptedBackend([
        AgentTurn("I'll update the file to add the item.", []),
        AgentTurn("", [call("read_file", path="~/Documents/lease.md")]),
        AgentTurn("Let me do that next.", []),          # second time: accepted as final
    ])
    res = _loop(home, be).run("add an item")
    assert [s.name for s in res.steps] == ["read_file"]
    nudge = be.seen[1][-1]
    assert nudge["role"] == "user" and "call the tool" in nudge["content"]
    assert res.status == "done" and res.answer == "Let me do that next."


def test_a_plain_answer_is_not_nudged(home):
    be2 = ScriptedBackend([AgentTurn("Your lease renews on 2027-03-01.", [])])
    assert _loop(home, be2).run("lease?").answer == "Your lease renews on 2027-03-01."
    assert len(be2.seen) == 1


# ── grounding: no file facts without having looked in THIS run ─────────────

def test_file_claims_without_any_tool_call_get_a_look_first_nudge(home):
    b = ScriptedBackend([
        AgentTurn("There are 7 files: notes-2026.txt, photo.png", []),   # invented
        AgentTurn("", [call("list_dir", path="~/Documents")]),
        AgentTurn("There is 1 file: lease.md", []),
    ])
    res = _loop(home, b).run("how many files are in my Documents?")
    assert res.answer == "There is 1 file: lease.md"
    assert [s.name for s in res.steps] == ["list_dir"]
    assert any("look" in (m.get("content") or "").lower()
               for m in b.seen[-1] if m.get("role") == "user")


def test_still_ungrounded_after_the_nudge_is_never_passed_on(home):
    b = ScriptedBackend([
        AgentTurn("There are 7 files: a.txt, b.png", []),
        AgentTurn("Still 7 files: a.txt, b.png", []),
    ])
    res = _loop(home, b).run("how many files are in my Documents?")
    assert "a.txt" not in res.answer
    assert "couldn't check" in res.answer.lower()


def test_small_talk_needs_no_tools(home):
    b = ScriptedBackend([AgentTurn("Hi. What do you need?", [])])
    res = _loop(home, b).run("hi")
    assert res.answer == "Hi. What do you need?"


def test_claiming_a_change_without_making_one_is_nudged_then_replaced(home):
    be = ScriptedBackend([
        AgentTurn("I've updated the rent in the lease.", []),
        AgentTurn("Done, I changed it.", []),
    ])
    res = _loop(home, be).run("change the rent")
    assert res.status == "done" and "haven't changed anything" in res.answer
    assert "not changed anything" in be.seen[1][-1]["content"]


def test_an_honest_nothing_changed_answer_is_not_nudged(home):
    be = ScriptedBackend([AgentTurn("I haven't changed anything; which file?", [])])
    res = _loop(home, be).run("change the rent")
    assert res.answer.startswith("I haven't changed anything; which")
