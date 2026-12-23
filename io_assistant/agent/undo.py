"""Undo an agent run from its journal. Deterministic; the user triggers it,
never the model.

Steps are reversed newest first. Anything the user changed after IO's write
(hash differs, a path is taken again) is skipped and reported as a conflict,
never overwritten.
"""
from __future__ import annotations

import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select

from io_assistant.agent.write import _atomic_write, sha256_of
from io_assistant.db import models as m
from io_assistant.resolve.dates import local_now

__all__ = ["UndoError", "UndoReport", "undo_run", "prune_undo"]


class UndoError(Exception):
    pass


@dataclass
class UndoReport:
    done: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)


def _reverse(u: dict, rep: UndoReport) -> None:
    op = u.get("op")
    if op == "create":
        p = Path(u["path"])
        if not p.exists():
            rep.done.append(f"{p} already gone")
        elif sha256_of(p) != u["post"]:
            rep.conflicts.append(f"{p}: changed since IO wrote it; left as is")
        else:
            p.unlink()
            rep.done.append(f"removed {p}")
    elif op == "overwrite":
        p, pre = Path(u["path"]), Path(u["pre"])
        if not pre.exists():
            rep.conflicts.append(f"{p}: the saved original is gone (pruned); left as is")
        elif not p.exists():
            rep.conflicts.append(f"{p}: no longer exists; original kept at {pre}")
        elif sha256_of(p) != u["post"]:
            rep.conflicts.append(f"{p}: changed since IO edited it; left as is")
        else:
            _atomic_write(p, pre.read_bytes())
            rep.done.append(f"restored {p}")
    elif op == "copy":
        root = Path(u["root"])
        base = root.parent if not u.get("is_dir") else root
        for rel, size, mtime_ns in u.get("files", []):
            f = base / rel if rel else root
            try:
                st = f.stat()
            except OSError:
                continue
            if st.st_size != size or st.st_mtime_ns != mtime_ns:
                rep.conflicts.append(f"{f}: changed since IO copied it; left as is")
            else:
                f.unlink()
                rep.done.append(f"removed {f}")
        for rel in sorted(u.get("dirs", []), key=len, reverse=True):
            d = root / rel if rel else root
            try:
                d.rmdir()
                rep.done.append(f"removed folder {d}")
            except FileNotFoundError:
                pass
            except OSError:
                rep.conflicts.append(f"{d}: has other files in it; left in place")
    elif op == "mkdir":
        top = Path(u["path"])
        if top.is_dir():
            for d, _dirs, _files in sorted(os.walk(top), key=lambda t: -len(t[0])):
                try:
                    Path(d).rmdir()
                except OSError:
                    pass
        if top.exists():
            rep.conflicts.append(f"{top}: not empty; left in place")
        else:
            rep.done.append(f"removed folder {top}")
    elif op == "move":
        src, dst = Path(u["src"]), Path(u["dst"])
        if not dst.exists():
            rep.conflicts.append(f"{dst}: no longer there; can't move it back")
        elif src.exists():
            rep.conflicts.append(f"{src}: taken again; left {dst} where it is")
        else:
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dst), str(src))
            rep.done.append(f"moved {dst} back to {src}")
    elif op == "trash":
        p, trashed, info = Path(u["path"]), Path(u["trashed"]), Path(u["info"])
        if not trashed.exists():
            rep.conflicts.append(f"{p}: no longer in the trash")
        elif p.exists():
            rep.conflicts.append(f"{p}: taken again; the deleted copy stays in the trash")
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(trashed), str(p))
            info.unlink(missing_ok=True)
            rep.done.append(f"restored {p} from the trash")


def undo_run(session, run_id: int) -> UndoReport:
    run = session.get(m.AgentRun, run_id)
    if run is None:
        raise UndoError(f"no agent run {run_id}")
    if run.undone_at is not None:
        raise UndoError(f"run {run_id} was already undone")
    steps = session.execute(
        select(m.AgentStep).where(m.AgentStep.run_id == run_id, m.AgentStep.undo.is_not(None))
        .order_by(m.AgentStep.seq.desc())).scalars().all()
    rep = UndoReport()
    for st in steps:
        if not isinstance(st.undo, dict):
            continue
        try:
            _reverse(st.undo, rep)
        except OSError as e:
            rep.conflicts.append(f"step {st.seq} ({st.tool}): {e}")
    run.undone_at = local_now()
    session.flush()
    return rep


def prune_undo(root: Path, *, keep_days: int) -> None:
    """Drop per-run pre-image folders older than keep_days."""
    if not root.is_dir():
        return
    cutoff = time.time() - keep_days * 86400
    for d in root.iterdir():
        try:
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass
