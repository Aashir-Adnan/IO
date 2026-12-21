"""The chat side of a handoff: deterministic prechecks, project lookup, gates.

No model call anywhere here. The orchestrator calls `CodingTurn.precheck`
before planning; a reply to one of this module's gates comes back through
`CodingTurn.resolve`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import io_assistant
from io_assistant.coding.intent import parse_followup, parse_handoff
from io_assistant.coding.jobs import Busy
from io_assistant.coding.projects import find_repos
from io_assistant.models_domain import CodingCard

__all__ = ["CodingTurn", "CodingReply", "PendingCodingChoice", "PendingCodingMerge"]

_YES = re.compile(r"^\s*(y|yes|yeah|yep|sure|ok|okay|allow|go ahead|do it|merge)\b", re.I)


@dataclass
class CodingReply:
    message: str
    kind: str = "answer"            # answer | gate
    pending: object = None
    gate_kind: str | None = None
    cards: list = field(default_factory=list)


@dataclass
class PendingCodingChoice:
    """"Which one?" — several repos match the name. (No `text` field: the
    service replays a pending's `.text` as the turn's input.)"""
    candidates: list
    work: str


@dataclass
class PendingCodingMerge:
    job_id: str


def _io_private() -> list[Path]:
    pkg = Path(io_assistant.__file__).resolve().parent
    checkout = pkg.parent if (pkg.parent / "pyproject.toml").exists() else pkg
    return [checkout, Path("~/.local/share/io").expanduser().resolve()]


def _fmt(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 60}m {sec % 60:02d}s" if sec >= 60 else f"{sec}s"


def _card(job) -> CodingCard:
    return CodingCard(job_id=job.id, project=job.project.name,
                      branch=job.wt.branch, work=job.work)


class CodingTurn:
    def __init__(self, config, manager, roots_fn):
        self._cfg = config.coding
        self._mgr = manager
        self._roots = roots_fn          # () -> list[Path]: folders IO may read

    # --- entry -----------------------------------------------------------
    def precheck(self, text: str) -> CodingReply | None:
        follow = parse_followup(text)
        if follow and self._mgr.latest() is not None:
            return self._follow(follow)
        h = parse_handoff(text)
        if h is None:
            return None
        repos = find_repos(h.project, self._roots(), depth=self._cfg.search_depth,
                           deny=_io_private())
        repos = [r for r in repos if not any(p == r or p in r.parents or r in p.parents
                                             for p in _io_private())]
        if not repos:
            if not h.strong:
                return None            # "the dishes done on Monday": not ours
            return CodingReply(
                f"I couldn't find a git project called “{h.project}” in the folders I can "
                "reach. Add its folder to IO's file access first, or check the name.")
        if len(repos) > 1:
            lines = "\n".join(f"{i}. {r}" for i, r in enumerate(repos, 1))
            return CodingReply(
                f"More than one project is called “{h.project}” — which one?\n{lines}",
                kind="gate", pending=PendingCodingChoice(repos, h.work),
                gate_kind="choice")
        return self._start(repos[0], h.work)

    def resolve(self, pending, text: str) -> CodingReply:
        if isinstance(pending, PendingCodingChoice):
            mt = re.match(r"^\s*(\d+)\b", text or "")
            if mt and 1 <= int(mt.group(1)) <= len(pending.candidates):
                return self._start(pending.candidates[int(mt.group(1)) - 1], pending.work)
            return CodingReply("Okay — I won't start anything.")
        if _YES.match(text or ""):
            out = self._mgr.merge(pending.job_id)
            return CodingReply(out.message)
        return CodingReply("Okay, I won't merge it. The branch stays as it is.")

    # --- actions ---------------------------------------------------------
    def _start(self, repo: Path, work: str) -> CodingReply:
        if (msg := self._mgr.unavailable()):
            return CodingReply(msg)
        try:
            job = self._mgr.start(repo, work)
        except Busy as b:
            return CodingReply(f"I'm already working on {b.job.project.name} "
                               f"(“{b.job.work}”). One at a time — say “cancel it” to stop it.",
                               cards=[_card(b.job)])
        except Exception as e:  # noqa: BLE001 — git refused (no commits, not a repo…)
            return CodingReply(f"I couldn't set up a branch in {repo.name}: {e}")
        mode = "your own Claude login (code leaves this machine)" if self._cfg.real_claude \
            else f"the local model {self._cfg.model}"
        return CodingReply(
            f"Handing “{work}” to Claude Code on {repo.name}, using {mode}. It works on its "
            f"own branch `{job.wt.branch}` — your checkout isn't touched until you say "
            "“merge it”.", cards=[_card(job)])

    def _follow(self, action: str) -> CodingReply:
        job = self._mgr.latest()
        snap = job.snapshot()
        card = [_card(job)]
        if action == "cancel":
            if job.status != "running":
                return CodingReply(f"Nothing is running — the last handoff is {job.status}.",
                                   cards=card)
            self._mgr.cancel(job.id)
            return CodingReply("Stopping Claude Code. The branch and its changes so far stay "
                               "on disk.", cards=card)
        if action == "status":
            if job.status == "running":
                return CodingReply(f"Working on {snap['project']}: {snap['step']} "
                                   f"({_fmt(snap['elapsed_s'])}, {len(snap['files_touched'])} "
                                   "file(s) changed).", cards=card)
            return CodingReply(f"The last handoff on {snap['project']} is {job.status}. "
                               f"{snap['summary']}".strip(), cards=card)
        # merge
        if job.status != "done":
            return CodingReply(f"The last handoff is {job.status}; only a finished one can "
                               "be merged.", cards=card)
        d = snap.get("diff") or {}
        return CodingReply(
            f"Merge `{snap['branch']}` into {snap['project']} "
            f"({d.get('files', 0)} file(s), +{d.get('insertions', 0)} −{d.get('deletions', 0)})? "
            "It merges locally and is never pushed.",
            kind="gate", pending=PendingCodingMerge(job.id), gate_kind="merge", cards=card)
