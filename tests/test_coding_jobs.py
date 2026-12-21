"""HandoffManager against a fake `claude` executable (a real subprocess that
prints stream-json and edits the worktree) and real git repos."""
import json
import os
import stat
import subprocess
import sys
import textwrap

import pytest

from io_assistant.coding.jobs import Busy, HandoffManager
from io_assistant.config import CodingConfig


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "proj"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.name", "Tester")
    _git(r, "config", "user.email", "t@example.invalid")
    (r / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (r / "test_calc.py").write_text("")
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "init")
    return r


def _fake_claude(tmp_path, body: str):
    p = tmp_path / "fake-claude"
    p.write_text(f"#!{sys.executable}\n" + textwrap.dedent(body))
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


GOOD = """
import json, os, sys, pathlib
def out(e): print(json.dumps(e), flush=True)
cwd = os.getcwd()
pathlib.Path(os.environ["FAKE_ARGS"]).write_text(json.dumps({"argv": sys.argv, "env": dict(os.environ)}))
out({"type": "system", "subtype": "init", "model": "m", "sandbox_enabled": True})
out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Edit",
     "input": {"file_path": cwd + "/calc.py", "old_string": "-", "new_string": "+"}}]}})
pathlib.Path("calc.py").write_text("def add(a, b):\\n    return a + b\\n")
out({"type": "result", "subtype": "success", "is_error": False, "result": "Fixed add.", "num_turns": 3})
"""

SLOW = """
import json, time
print(json.dumps({"type": "system", "subtype": "init", "model": "m"}), flush=True)
time.sleep(60)
"""

FAIL = """
import json, sys
print(json.dumps({"type": "result", "subtype": "success", "is_error": True,
                  "result": "API Error: Connection refused"}), flush=True)
sys.exit(1)
"""


class FakeBackend:
    def __init__(self):
        self.calls = []

    def release(self):
        self.calls.append("release")

    def warm(self):
        self.calls.append("warm")


def _mgr(tmp_path, body, **kw):
    cfg = CodingConfig(enabled=True, claude_bin=_fake_claude(tmp_path, body),
                       data_dir=str(tmp_path / "data"), **kw)
    unloaded = []
    backend = FakeBackend()
    m = HandoffManager(cfg, backend, unload=lambda: unloaded.append(cfg.model),
                       base_env={**os.environ, "FAKE_ARGS": str(tmp_path / "args.json"),
                                 "ANTHROPIC_API_KEY": "sk-secret"},
                       warm_async=False)
    return m, backend, unloaded


def test_happy_path(repo, tmp_path):
    m, backend, unloaded = _mgr(tmp_path, GOOD)
    job = m.start(repo, "fix the add function")
    assert m.wait(job.id, 20)
    s = job.snapshot()
    assert s["status"] == "done", s
    assert s["branch"] == "io/fix-the-add-function"
    assert s["files_touched"] == ["calc.py"]
    assert s["diff"]["files"] == 1 and "calc.py" in s["diff"]["text"]
    assert s["summary"] == "Fixed add."
    # the user's checkout is untouched until a merge
    assert "a - b" in (repo / "calc.py").read_text()
    assert _git(repo, "log", "-1", "--format=%s", "io/fix-the-add-function").startswith("IO handoff")
    # resources: IO's model out first, coding model unloaded, IO's model back
    assert backend.calls == ["release", "warm"] and unloaded
    # the child saw the local-only environment, never the user's key
    seen = json.loads((tmp_path / "args.json").read_text())
    assert seen["env"]["ANTHROPIC_API_KEY"] == ""
    assert seen["env"]["DISABLE_TELEMETRY"] == "1"
    assert "Bash(python3 test_calc.py:*)" in seen["argv"]
    # stream kept on disk
    assert (tmp_path / "data" / "jobs" / f"{job.id}.jsonl").read_text().count("\n") >= 3


def test_one_job_at_a_time(repo, tmp_path):
    m, *_ = _mgr(tmp_path, SLOW)
    job = m.start(repo, "do slow thing")
    with pytest.raises(Busy):
        m.start(repo, "another thing")
    assert m.cancel(job.id)
    assert m.wait(job.id, 20)
    assert job.snapshot()["status"] == "cancelled"
    # the worktree stays for inspection
    assert job.wt.path.exists()


def test_timeout(repo, tmp_path):
    m, *_ = _mgr(tmp_path, SLOW, max_minutes=0.02)
    job = m.start(repo, "slow thing here")
    assert m.wait(job.id, 30)
    assert job.snapshot()["status"] == "timeout"


def test_failure_reports_error_and_restores_model(repo, tmp_path):
    m, backend, _ = _mgr(tmp_path, FAIL)
    job = m.start(repo, "fix it now")
    assert m.wait(job.id, 20)
    s = job.snapshot()
    assert s["status"] == "failed" and "Connection refused" in s["summary"]
    assert backend.calls == ["release", "warm"]


def test_merge_only_after_done(repo, tmp_path):
    m, *_ = _mgr(tmp_path, GOOD)
    job = m.start(repo, "fix the add function")
    m.wait(job.id, 20)
    out = m.merge(job.id)
    assert out.ok, out.message
    assert "a + b" in (repo / "calc.py").read_text()
    assert job.snapshot()["status"] == "merged"
    assert not m.merge(job.id).ok          # twice → refused


def test_claude_missing(tmp_path):
    cfg = CodingConfig(enabled=True, claude_bin="definitely-not-claude-xyz",
                       data_dir=str(tmp_path))
    m = HandoffManager(cfg, None)
    msg = m.unavailable()
    assert msg and "install" in msg.lower()


def test_latest_and_get(repo, tmp_path):
    m, *_ = _mgr(tmp_path, GOOD)
    assert m.latest() is None
    job = m.start(repo, "fix the add function")
    m.wait(job.id, 20)
    assert m.latest() is job and m.get(job.id) is job and m.get("nope") is None
