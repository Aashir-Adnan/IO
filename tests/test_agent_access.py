"""Soft access: a path outside the allowed places pauses the run for a one-click
"Allow IO to work in <folder>"; approving continues the original request.
Hard stops (IO's own files, OS folders, credential stores, .git edits) never
ask — they say why and how to do it by hand."""
from __future__ import annotations

from pathlib import Path

import pytest

import io_assistant
from io_assistant.agent.fs import FsTools, HardStop, NeedAccess
from io_assistant.agent.loop import AgentLoop
from io_assistant.agent.types import AgentTurn, ToolCall
from io_assistant.config import AgentConfig, FilesConfig
from io_assistant.files.paths import AccessGate
from tests.test_agent_loop import ScriptedBackend, call


@pytest.fixture
def home(tmp_path):
    (tmp_path / "Documents").mkdir()
    (tmp_path / "Pictures" / "Trip").mkdir(parents=True)
    (tmp_path / "Pictures" / "Trip" / "a.txt").write_text("sunset\n")
    (tmp_path / "Pictures" / "Trip" / "b.jpg").write_bytes(b"\xff\xd8\xff" + b"\x00" * 99)
    (tmp_path / "Backup").mkdir()
    return tmp_path


def build(home, backend, always=None):
    files = FilesConfig(allowlist_roots=[str(home / "Documents")])
    cfg = AgentConfig()
    tools = FsTools(AccessGate(files), files, cfg, registered_keys=lambda: set(), home=home,
                    undo_root=home / ".undo", on_always=always)
    return AgentLoop(backend, tools, config=cfg), tools


def test_outside_path_raises_need_access_naming_the_folder(home):
    _, tools = build(home, ScriptedBackend([]))
    with pytest.raises(NeedAccess) as e:
        tools.run("read_file", {"path": str(home / "Pictures/Trip/a.txt")})
    assert e.value.folder == home / "Pictures/Trip"
    assert "access denied" in str(e.value)


def test_a_missing_file_outside_asks_for_its_existing_folder(home):
    _, tools = build(home, ScriptedBackend([]))
    with pytest.raises(NeedAccess) as e:
        tools.run("list_dir", {"path": str(home / "Pictures/NoSuch")})
    assert e.value.folder == home / "Pictures"


def test_read_outside_pauses_then_continues_after_allow(home):
    be = ScriptedBackend([
        AgentTurn("", [call("read_file", path=str(home / "Pictures/Trip/a.txt"))]),
        AgentTurn("It says sunset.", []),
    ])
    loop, _ = build(home, be)
    res = loop.run("what is in Trip/a.txt")
    assert res.status == "paused"
    assert res.pending.kind == "access"
    assert res.pending.folder == str(home / "Pictures/Trip")
    assert len(res.steps) == 0                                   # nothing ran, no error shown
    res = loop.resume(True)
    assert res.status == "done" and res.answer == "It says sunset."
    assert "sunset" in be.seen[1][-1]["content"]                 # the original call ran


def test_allow_for_this_task_covers_the_folder_below_but_not_beyond(home):
    be = ScriptedBackend([
        AgentTurn("", [call("read_file", path=str(home / "Pictures/Trip/a.txt"))]),
        AgentTurn("", [call("list_dir", i="c2", path=str(home / "Pictures/Trip"))]),
        AgentTurn("", [call("list_dir", i="c3", path=str(home / "Backup"))]),
        AgentTurn("ok", []),
    ])
    loop, _ = build(home, be)
    assert loop.run("x").status == "paused"
    res = loop.resume(True)
    assert res.status == "paused" and res.pending.folder == str(home / "Backup")  # a new ask


def test_decline_tells_the_model_and_nothing_is_read(home):
    be = ScriptedBackend([
        AgentTurn("", [call("read_file", path=str(home / "Pictures/Trip/a.txt"))]),
        AgentTurn("I couldn't open it without access; you can allow it and ask again.", []),
    ])
    loop, _ = build(home, be)
    loop.run("x")
    res = loop.resume(False)
    assert res.status == "done"
    assert "declined" in be.seen[1][-1]["content"]
    assert "sunset" not in be.seen[1][-1]["content"]


def test_always_registers_the_folder_as_a_location(home):
    seen = []
    be = ScriptedBackend([
        AgentTurn("", [call("read_file", path=str(home / "Pictures/Trip/a.txt"))]),
        AgentTurn("done", []),
    ])
    loop, _ = build(home, be, always=seen.append)
    loop.run("x")
    loop.resume(True, scope="always")
    assert seen == [home / "Pictures/Trip"]


def test_task_scope_does_not_register(home):
    seen = []
    be = ScriptedBackend([AgentTurn("", [call("read_file", path=str(home / "Pictures/Trip/a.txt"))]),
                          AgentTurn("done", [])])
    loop, _ = build(home, be, always=seen.append)
    loop.run("x")
    loop.resume(True, scope="task")
    assert seen == []


def test_copy_outside_to_outside_asks_per_folder_then_copies_with_no_extra_grant_ask(home):
    be = ScriptedBackend([
        AgentTurn("", [call("copy", src=str(home / "Pictures/Trip"), dst=str(home / "Backup"))]),
        AgentTurn("Copied Trip to Backup.", []),
    ])
    loop, _ = build(home, be)
    res = loop.run("copy my Trip folder to Backup")
    asked = []
    while res.status == "paused":
        asked.append((res.pending.kind, res.pending.folder))
        res = loop.resume(True)
    assert asked == [("access", str(home / "Pictures/Trip")), ("access", str(home / "Backup"))]
    assert res.status == "done"
    assert (home / "Backup/Trip/a.txt").read_text() == "sunset\n"
    assert res.grants                                            # the write was authorised by the same click


def test_inside_the_roots_a_write_still_asks_for_a_grant(home):
    be = ScriptedBackend([
        AgentTurn("", [call("write_file", path=str(home / "Documents/n.txt"), content="hi")]),
        AgentTurn("done", []),
    ])
    loop, _ = build(home, be)
    res = loop.run("x")
    assert res.status == "paused" and res.pending.kind == "grant"


@pytest.mark.parametrize("rel", ["/etc/passwd", "/usr/bin", "/boot", "/sys/kernel", "/proc/cpuinfo",
                                 "~/.ssh/id_ed25519", "~/.gnupg", "~/.config/io/config.toml",
                                 "~/.mozilla/firefox", "~/.config/google-chrome/Default",
                                 "~/.local/share/keyrings/login.keyring", "/"])
def test_hard_stops_never_ask(home, rel):
    be = ScriptedBackend([AgentTurn("", [call("list_dir", path=rel)]),
                          AgentTurn("I can't touch that; here's how to do it yourself.", [])])
    loop, _ = build(home, be)
    res = loop.run("x")
    assert res.status == "done"                                  # no pause, no button
    msg = be.seen[1][-1]["content"]
    assert "off-limits" in msg and "themselves" in msg             # why + the way out


def test_ios_own_checkout_is_a_hard_stop(home):
    checkout = Path(io_assistant.__file__).resolve().parents[1]
    _, tools = build(home, ScriptedBackend([]))
    with pytest.raises(HardStop):
        tools.run("read_file", {"path": str(checkout / "pyproject.toml")})


def test_private_key_files_are_hard_stops_even_inside_an_allowed_folder(home):
    (home / "Documents/id_rsa").write_text("KEY")
    _, tools = build(home, ScriptedBackend([]))
    with pytest.raises(HardStop):
        tools.run("read_file", {"path": str(home / "Documents/id_rsa")})


def test_git_edit_is_a_hard_stop_but_not_a_pause(home):
    g = home / "Documents/proj/.git"
    g.mkdir(parents=True)
    (g / "HEAD").write_text("ref: refs/heads/main\n")
    be = ScriptedBackend([
        AgentTurn("", [call("read_file", path=str(g / "HEAD"))]),
        AgentTurn("", [call("edit_file", i="c2", path=str(g / "HEAD"), old="main", new="x")]),
        AgentTurn("done", []),
    ])
    loop, _ = build(home, be)
    res = loop.run("x")
    assert res.status == "done"
    assert "refs/heads/main" in be.seen[1][-1]["content"]
    assert ".git" in be.seen[2][-1]["content"]


def test_a_symlink_out_of_a_root_asks_for_the_real_folder(home):
    (home / "Documents/pics").symlink_to(home / "Pictures")
    _, tools = build(home, ScriptedBackend([]))
    with pytest.raises(NeedAccess) as e:
        tools.run("list_dir", {"path": str(home / "Documents/pics/Trip")})
    assert e.value.folder == home / "Pictures/Trip"


def test_dotdot_escape_asks_never_silently_reads(home):
    _, tools = build(home, ScriptedBackend([]))
    with pytest.raises(NeedAccess):
        tools.run("read_file", {"path": str(home / "Documents/../Pictures/Trip/a.txt")})


def test_asking_for_the_whole_home_folder_is_refused_with_a_hint(home):
    _, tools = build(home, ScriptedBackend([]))
    with pytest.raises(Exception, match="whole home folder"):
        tools.run("make_dir", {"path": "~/.Backup"})
