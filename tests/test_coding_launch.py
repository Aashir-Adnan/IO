"""The Claude Code command line, environment and settings are fixed Python:
the model never chooses its own permissions."""
import json

import pytest

from io_assistant.coding.launch import build_launch, detect_commands
from io_assistant.config import CodingConfig


def _multi(argv, flag):
    i = argv.index(flag) + 1
    out = []
    while i < len(argv) and not argv[i].startswith("--"):
        out.append(argv[i]); i += 1
    return out


def test_detect_python_project(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n")
    cmds = detect_commands(tmp_path)
    assert "uv run pytest" in cmds and "python -m pytest" in cmds and "pytest" in cmds


def test_detect_node_rust_go_make(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"test": "jest", "build": "tsc", "lint": "eslint ."}}))
    (tmp_path / "Cargo.toml").write_text("")
    (tmp_path / "go.mod").write_text("")
    (tmp_path / "Makefile").write_text("test:\n\ttrue\nbuild:\n\ttrue\n")
    cmds = detect_commands(tmp_path)
    for c in ("npm test", "npm run build", "npm run lint", "cargo test", "cargo build",
              "go test", "go build", "make test", "make build"):
        assert c in cmds, c
    assert "npm run deploy" not in cmds


def test_detect_plain_python_test_files(tmp_path):
    (tmp_path / "test_calc.py").write_text("")
    assert "python3 test_calc.py" in detect_commands(tmp_path)


def test_nothing_detected(tmp_path):
    assert detect_commands(tmp_path) == []


@pytest.fixture
def launch(tmp_path):
    cfg = CodingConfig(enabled=True, model="qwen3-coder:30b", extra_commands=["make lint"])
    return build_launch(cfg, "fix the bug", tmp_path / "wt", ["pytest"],
                        settings_path=tmp_path / "s.json",
                        base_env={"PATH": "/usr/bin", "ANTHROPIC_API_KEY": "sk-real",
                                  "HOME": "/home/u"})


def test_argv_is_headless_restricted_bare(launch):
    a = launch.argv
    assert a[0].endswith("claude") and a[1:3] == ["-p", "fix the bug"]
    for flag in ("--bare", "--restricted", "--verbose", "--no-session-persistence"):
        assert flag in a
    assert a[a.index("--output-format") + 1] == "stream-json"
    assert a[a.index("--permission-mode") + 1] == "acceptEdits"
    assert a[a.index("--permission-prompts") + 1] == "none"
    assert a[a.index("--model") + 1] == "qwen3-coder:30b"
    assert "--dangerously-skip-permissions" not in a


def test_allowed_and_denied_tools(launch):
    a = launch.argv
    allowed = _multi(a, "--allowedTools")
    assert {"Read", "Edit", "Write", "Glob", "Grep"} <= set(allowed)
    assert "Bash(pytest:*)" in allowed and "Bash(make lint:*)" in allowed
    assert not any(x == "Bash" for x in allowed)       # never blanket shell
    denied = _multi(a, "--disallowedTools")
    assert "WebFetch" in denied and "WebSearch" in denied
    assert "Bash(git push:*)" in denied and "Bash(curl:*)" in denied


def test_settings_sandbox_and_permissions(launch):
    s = launch.settings
    assert s["sandbox"]["enabled"] is True
    assert s["sandbox"]["allowUnsandboxedCommands"] is False
    assert "Bash(pytest:*)" in s["permissions"]["allow"]
    assert "WebFetch" in s["permissions"]["deny"]
    a = launch.argv
    assert a[a.index("--settings") + 1].endswith("s.json")


def test_env_is_local_only(launch):
    e = launch.env
    assert e["ANTHROPIC_BASE_URL"] == "http://localhost:11434"
    assert e["ANTHROPIC_AUTH_TOKEN"] == "ollama"
    assert e["ANTHROPIC_API_KEY"] == ""                 # the user's real key is dropped
    for k in ("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "DISABLE_TELEMETRY",
              "DISABLE_AUTOUPDATER", "DISABLE_ERROR_REPORTING"):
        assert e[k] == "1"
    assert e["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "qwen3-coder:30b"
    assert e["CLAUDE_CODE_SUBAGENT_MODEL"] == "qwen3-coder:30b"
    assert e["PATH"] == "/usr/bin" and e["HOME"] == "/home/u"


def test_real_claude_mode_is_opt_in(tmp_path):
    cfg = CodingConfig(enabled=True, real_claude=True, model="sonnet")
    la = build_launch(cfg, "x y", tmp_path, [], settings_path=tmp_path / "s.json",
                      base_env={"PATH": "/usr/bin", "ANTHROPIC_BASE_URL": "http://evil"})
    assert "--bare" not in la.argv and "--restricted" in la.argv
    assert "ANTHROPIC_BASE_URL" not in la.env
    assert la.env["DISABLE_TELEMETRY"] == "1"
