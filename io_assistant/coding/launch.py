"""The Claude Code command line for one handoff. Pure: the permissions, model
and environment are fixed here, never chosen by the model.

Boundary (spec 2026-12-21-claude-code-handoff):
- `--restricted`: user/project settings files are ignored (a repo can't widen
  its own permissions) and the file tools are confined to the worktree.
- `--permission-prompts none`: nobody can answer a prompt, so anything not
  allowed below is denied.
- Bash only for the project's detected test/build commands, inside the
  bubblewrap sandbox (writes limited to the worktree, no network) — an
  allowed test command runs code the model can write.
- Local mode: `--bare` + `ANTHROPIC_BASE_URL` = the local model server, and
  Claude Code's own nonessential traffic switched off.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from io_assistant.config import CodingConfig

__all__ = ["Launch", "build_launch", "detect_commands", "FILE_TOOLS"]

FILE_TOOLS = ["Read", "Edit", "Write", "Glob", "Grep"]
_DENY = ["WebFetch", "WebSearch", "Bash(git push:*)", "Bash(git remote:*)",
         "Bash(git config:*)", "Bash(curl:*)", "Bash(wget:*)", "Bash(ssh:*)",
         "Bash(scp:*)", "Bash(sudo:*)", "Bash(rm -rf:*)"]
_NPM_SCRIPTS = ("test", "build", "lint", "typecheck", "check", "format")
_MAKE_TARGETS = ("test", "build", "check", "lint")

# the variables that keep Claude Code from calling home (names checked
# against code.claude.com/docs/en/env-vars, 2026-12-21)
QUIET_ENV = {
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "DISABLE_TELEMETRY": "1",
    "DISABLE_AUTOUPDATER": "1",
    "DISABLE_ERROR_REPORTING": "1",
    "CLAUDE_CODE_DISABLE_TERMINAL_TITLE": "1",
    "CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY": "1",
}
_STRIP_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
              "ANTHROPIC_MODEL", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")


@dataclass
class Launch:
    argv: list[str]
    env: dict[str, str]
    settings: dict = field(default_factory=dict)


def detect_commands(repo: Path) -> list[str]:
    """The project's own test/build commands, from its files."""
    repo = Path(repo)
    out: list[str] = []
    if (repo / "pyproject.toml").exists() or (repo / "setup.py").exists() \
            or (repo / "pytest.ini").exists():
        out += ["uv run pytest", "python -m pytest", "python3 -m pytest", "pytest"]
    pkg = repo / "package.json"
    if pkg.exists():
        try:
            scripts = (json.loads(pkg.read_text()) or {}).get("scripts") or {}
        except (OSError, ValueError, AttributeError):
            scripts = {}
        if "test" in scripts:
            out.append("npm test")
        out += [f"npm run {s}" for s in _NPM_SCRIPTS if s in scripts]
    if (repo / "Cargo.toml").exists():
        out += ["cargo test", "cargo build", "cargo check"]
    if (repo / "go.mod").exists():
        out += ["go test", "go build", "go vet"]
    mk = repo / "Makefile"
    if mk.exists():
        try:
            text = mk.read_text(errors="replace")
        except OSError:
            text = ""
        out += [f"make {t}" for t in _MAKE_TARGETS if f"\n{t}:" in "\n" + text]
    if not out:
        # a bare script repo: its own top-level test files, run directly
        out += [f"python3 {p.name}" for p in sorted(repo.glob("test_*.py"))]
        out += [f"python3 {p.name}" for p in sorted(repo.glob("*_test.py"))]
    return list(dict.fromkeys(out))


def build_launch(cfg: CodingConfig, work: str, cwd: Path, commands: list[str], *,
                 settings_path: Path, base_env: Mapping[str, str]) -> Launch:
    cmds = list(dict.fromkeys([*commands, *cfg.extra_commands]))
    bash = [f"Bash({c}:*)" for c in cmds]
    allow = FILE_TOOLS + bash
    settings = {
        "sandbox": {"enabled": True, "autoAllowBashIfSandboxed": False,
                    "allowUnsandboxedCommands": False},
        "permissions": {"defaultMode": "acceptEdits", "allow": allow, "deny": list(_DENY)},
    }
    argv = [cfg.claude_bin, "-p", work,
            "--output-format", "stream-json", "--verbose",
            "--restricted",
            "--model", cfg.model,
            "--permission-mode", "acceptEdits",
            "--permission-prompts", "none",
            "--tools", ",".join(FILE_TOOLS + (["Bash"] if bash else [])),
            "--settings", str(settings_path),
            "--no-session-persistence",
            "--allowedTools", *allow,
            "--disallowedTools", *_DENY]
    env = {k: v for k, v in base_env.items() if k not in _STRIP_ENV}
    env.update(QUIET_ENV)
    if not cfg.real_claude:
        argv.insert(3, "--bare")
        env.update({
            "ANTHROPIC_BASE_URL": cfg.base_url.rstrip("/"),
            "ANTHROPIC_AUTH_TOKEN": "ollama",     # Ollama doesn't check it
            "ANTHROPIC_API_KEY": "",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": cfg.model,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": cfg.model,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": cfg.model,
            "CLAUDE_CODE_SUBAGENT_MODEL": cfg.model,
        })
    return Launch(argv=argv, env=env, settings=settings)
