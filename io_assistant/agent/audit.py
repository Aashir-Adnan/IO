"""Audit log for agent runs: one row per run, one per tool step."""
from __future__ import annotations

from io_assistant.db import models as m
from io_assistant.resolve.dates import local_now

__all__ = ["AgentAudit"]

_DIGEST_CHARS = 500


def _digest(text: str) -> str:
    text = text or ""
    if len(text) <= _DIGEST_CHARS:
        return text
    return text[:_DIGEST_CHARS - 40] + f" …[{len(text)} chars total]"


class AgentAudit:
    def __init__(self, session):
        self._s = session
        self._seq: dict[int, int] = {}

    def start(self, goal: str, *, model: str | None) -> m.AgentRun:
        run = m.AgentRun(goal=goal, status="running", model=model)
        self._s.add(run)
        self._s.flush()
        self._seq[run.id] = 0
        return run

    def step(self, run: m.AgentRun, *, tool: str, args: dict, ok: bool,
             result: str, approved_by_user: bool | None = None,
             undo: dict | None = None) -> m.AgentStep:
        self._seq[run.id] = self._seq.get(run.id, 0) + 1
        st = m.AgentStep(run_id=run.id, seq=self._seq[run.id], tool=tool,
                         args=args if isinstance(args, dict) else {"_raw": str(args)},
                         ok=ok, result_digest=_digest(result),
                         approved_by_user=approved_by_user, undo=undo,
                         pre_image_path=(undo or {}).get("pre"))
        self._s.add(st)
        self._s.flush()
        return st

    def set_status(self, run: m.AgentRun, status: str, *, grants: list[str] | None = None) -> None:
        run.status = status
        if grants is not None:
            run.grants = list(grants)
        self._s.flush()

    def finish(self, run: m.AgentRun, *, status: str, answer: str | None,
               grants: list[str] | None = None) -> None:
        run.status = status
        if grants is not None:
            run.grants = list(grants)
        run.answer = answer
        run.ended_at = local_now()
        self._s.flush()
