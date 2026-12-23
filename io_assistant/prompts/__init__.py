"""Prompt templates. IO's personality (persona.txt) is prepended to every
prompt whose output the user reads; classification prompts stay neutral."""
from __future__ import annotations

from importlib import resources

__all__ = ["load_prompt", "persona", "VOICED"]

# prompts that write text the user reads (answers, confirmations, the agent)
VOICED = frozenset({"respond.txt", "acknowledge.txt", "file_answer.txt", "agent_system.txt",
                    "mail_summary.txt", "mail_agent.txt", "explain.txt"})


def _read(name: str) -> str:
    return resources.files("io_assistant.prompts").joinpath(name).read_text()


def persona() -> str:
    return _read("persona.txt")


def load_prompt(name: str) -> str:
    text = _read(name)
    return persona() + text if name in VOICED else text
