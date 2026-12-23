"""Drive tools inside the agent loop: reads run, uploads pause for Allow and
re-check what was shown, nothing is offered when Drive isn't connected."""
from __future__ import annotations

import pytest

from io_assistant.agent.fs import FsTools
from io_assistant.agent.loop import AgentLoop
from io_assistant.agent.tools import READ_TOOLS, WRITE_TOOLS
from io_assistant.agent.types import AgentTurn, ToolCall
from io_assistant.config import AgentConfig, DriveConfig, FilesConfig
from io_assistant.drive.connector import DriveConnector
from io_assistant.drive.tools import DRIVE_SPECS, DriveTools
from io_assistant.files.paths import AccessGate
from tests.fake_drive import FakeDrive
from tests.test_agent_loop import ScriptedBackend, call
from tests.test_drive_connector import FakeAuth


@pytest.fixture()
def drive():
    d = FakeDrive()
    yield d
    d.close()


@pytest.fixture()
def home(tmp_path):
    (tmp_path / "Documents").mkdir()
    (tmp_path / "Documents" / "r.txt").write_text("report body")
    (tmp_path / "Secret").mkdir()
    (tmp_path / "Secret" / "s.txt").write_text("nope")
    return tmp_path


@pytest.fixture()
def loop(config, home, drive):
    config.sync.client_id, config.sync.client_secret = "cid", "csecret"
    config.drive = DriveConfig(download_dir=str(home / "dl"))

    def make(backend, *, auth=None, writes=True):
        files = FilesConfig(allowlist_roots=[str(home / "Documents")])
        agent = AgentConfig(writes=writes)
        fs = FsTools(AccessGate(files), files, agent, registered_keys=lambda: set(), home=home)
        conn = DriveConnector(config, auth=auth or FakeAuth(), api=drive.base,
                              token_uri=drive.token_uri, sleep=lambda s: None)
        return AgentLoop(backend, fs, config=agent, drive=DriveTools(conn, fs))
    return make


def test_specs_are_read_read_write():
    assert [(s.name, s.kind) for s in DRIVE_SPECS] == [
        ("drive_list", "read"), ("drive_download", "read"), ("drive_upload", "write")]
    assert {s.name for s in DRIVE_SPECS}.isdisjoint({s.name for s in READ_TOOLS + WRITE_TOOLS})


def test_not_connected_offers_no_drive_tools(home, drive, loop):
    be = ScriptedBackend([AgentTurn("ok", [])])
    loop(be, auth=FakeAuth(token=None)).run("hi")
    assert not any(n.startswith("drive_") for n in be.tool_names[0])
    assert drive.requests == []


def test_connected_offers_them_and_read_only_mode_hides_upload(home, drive, loop):
    be = ScriptedBackend([AgentTurn("ok", [])])
    loop(be).run("hi")
    assert {"drive_list", "drive_download", "drive_upload"} <= set(be.tool_names[0])
    be = ScriptedBackend([AgentTurn("ok", [])])
    loop(be, writes=False).run("hi")
    assert "drive_upload" not in be.tool_names[0] and "drive_list" in be.tool_names[0]


def test_list_and_download_run_without_a_prompt(home, drive, loop):
    drive.add("lease.pdf", b"%PDF")
    be = ScriptedBackend([
        AgentTurn("", [call("drive_list", i="a")]),
        AgentTurn("", [ToolCall(id="b", name="drive_download", args={"name": "lease.pdf"})]),
        AgentTurn("done", [])])
    res = loop(be).run("get my lease from drive")
    assert res.status == "done" and [s.ok for s in res.steps] == [True, True]
    assert "lease.pdf" in be.seen[1][-1]["content"]
    assert (home / "dl" / "lease.pdf").read_bytes() == b"%PDF"


def test_upload_pauses_for_allow_and_nothing_is_sent_until_then(home, drive, loop):
    be = ScriptedBackend([AgentTurn("", [call("drive_upload", path="~/Documents/r.txt")]),
                          AgentTurn("uploaded", [])])
    lp = loop(be)
    res = lp.run("upload r.txt to my drive")
    assert res.status == "paused" and res.pending.kind == "drive_upload"
    assert "r.txt" in res.pending.detail and "IO uploads" in res.pending.detail
    assert not drive.files and not any("upload" in p for _, p in drive.requests)
    res = lp.resume(approve=True)
    assert res.status == "done" and drive.named("r.txt")[0]["_content"] == b"report body"


def test_declined_upload_sends_nothing(home, drive, loop):
    be = ScriptedBackend([AgentTurn("", [call("drive_upload", path="~/Documents/r.txt")]),
                          AgentTurn("ok, not uploaded", [])])
    lp = loop(be)
    lp.run("upload")
    res = lp.resume(approve=False)
    assert res.status == "done" and not drive.files
    assert "declined" in be.seen[1][-1]["content"]


def test_upload_of_a_path_outside_the_gate_is_refused_without_asking(home, drive, loop):
    be = ScriptedBackend([AgentTurn("", [call("drive_upload", path="~/Secret/s.txt")]),
                          AgentTurn("can't", [])])
    res = loop(be).run("upload s.txt")
    assert res.status == "done" and res.steps[0].ok is False
    assert "access denied" in be.seen[1][-1]["content"] and not drive.files


def test_file_changed_between_approval_and_upload_is_not_sent(home, drive, loop):
    be = ScriptedBackend([AgentTurn("", [call("drive_upload", path="~/Documents/r.txt")]),
                          AgentTurn("x", [])])
    lp = loop(be)
    lp.run("upload")
    (home / "Documents" / "r.txt").write_text("changed after it was shown")
    lp.resume(approve=True)
    assert not drive.files and "changed after" in be.seen[1][-1]["content"]


def test_drive_errors_are_tool_errors_with_short_messages(home, drive, loop):
    drive.revoke()
    be = ScriptedBackend([AgentTurn("", [call("drive_list")]), AgentTurn("x", [])])
    loop(be).run("list drive")
    assert "Connect Drive files" in be.seen[1][-1]["content"]
