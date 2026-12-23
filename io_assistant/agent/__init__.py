"""System access: a gated, multi-step tool loop (spec 2026-12-12)."""
from __future__ import annotations

from pathlib import Path

__all__ = ["build_agent", "UNDO_ROOT"]

UNDO_ROOT = Path("~/.local/share/io/agent-undo")


def build_agent(config, session, backend, *, on_step=None, drive=None):
    """Wire an AgentLoop for one run inside `session` (audit rows are written
    there; the caller commits). Reach = the [files] AccessGate plus registered
    paths. Writes pause the run for a per-folder grant; see AgentLoop."""
    from io_assistant.agent.audit import AgentAudit
    from io_assistant.agent.fs import FsTools
    from io_assistant.agent.loop import AgentLoop
    from io_assistant.agent.undo import prune_undo
    from io_assistant.files.paths import AccessGate
    from io_assistant.files.store import FileIndex

    undo_root = UNDO_ROOT.expanduser()
    prune_undo(undo_root, keep_days=config.agent.undo_keep_days)
    index = FileIndex(lambda: session)
    tools = FsTools(AccessGate(config.files), config.files, config.agent,
                    registered_keys=lambda: index.authorized_keys(session),
                    undo_root=undo_root)
    model = config.backend.instruct_model
    drive_tools = None
    if drive is not None:                  # a DriveConnector: Drive tools only while connected
        from io_assistant.drive.tools import DriveTools

        drive_tools = DriveTools(drive, tools)
    return AgentLoop(backend, tools, config=config.agent, audit=AgentAudit(session),
                     on_step=on_step, model=model, drive=drive_tools)
