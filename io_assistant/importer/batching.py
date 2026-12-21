"""Pack prefiltered sentences into as few extraction calls as possible.

Each batch is one `Backend.extract` call through the existing prompt: the
lines go in as one INPUT, one "- sentence" per line. Sentences are packed in
time order. The cap keeps the prompt plus the JSON answer well inside the
local model's context (`agent.num_ctx`, shared by every local call)."""
from __future__ import annotations

from dataclasses import dataclass, field

from io_assistant.importer.prefilter import Candidate

__all__ = ["Batch", "make_batches", "MAX_CHARS", "MAX_LINES"]

MAX_CHARS = 2000
MAX_LINES = 20


@dataclass
class Batch:
    lines: list[Candidate] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(f"- {c.text}" for c in self.lines)


def make_batches(cands: list[Candidate], *, max_chars: int = MAX_CHARS,
                 max_lines: int = MAX_LINES) -> list[Batch]:
    batches: list[Batch] = []
    cur = Batch()
    size = 0
    for c in cands:
        add = len(c.text) + 2 + (1 if cur.lines else 0)
        if cur.lines and (size + add > max_chars or len(cur.lines) >= max_lines):
            batches.append(cur)
            cur, size = Batch(), 0
            add = len(c.text) + 2
        cur.lines.append(c)
        size += add
    if cur.lines:
        batches.append(cur)
    return batches
