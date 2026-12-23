"""Background summariser: never in a user's critical path.

Two layers (see .claude/knowledge/conversation-context.md):

1. The deterministic fold (summary.py) — instant, no model. ``kick()`` runs it
   on this thread right after a reply is sent, so the next turn finds the
   summary current (and ``ContextManager.context`` catches up inline if not).
2. An optional model "gist" — one short local call. It starts only when no
   chat turn has run for ``polish_idle_s`` and at least ``polish_every`` turns
   have been folded since the last gist; it uses its OWN backend handle with
   an interrupt wired to the turn gate, so the moment a user message arrives
   the streaming request is closed (Ollama stops generating on disconnect)
   and the polish is requeued for the next quiet moment. A turn therefore
   never waits for it, and if the polish is late or aborted the previous gist
   (or none) is simply used: stale beats blocked.
"""
from __future__ import annotations

import logging
import threading
import time

from sqlalchemy import select

from io_assistant.backend.interface import ModelCallPreempted
from io_assistant.db import models as m

log = logging.getLogger("io.summariser")

__all__ = ["Summariser"]


class Summariser:
    def __init__(self, manager, session_factory, backend, gate, *, polish: bool = True,
                 every: int = 6, idle_s: float = 20.0, poll_s: float = 1.0):
        self._mgr = manager
        self._sf = session_factory
        self._backend = backend          # None => deterministic only
        self._gate = gate                # TurnGate: idle() / interrupted(seq) / seq
        self._polish = polish and backend is not None
        self._every = every
        self._idle_s = idle_s
        self._poll = poll_s
        self._todo: dict[int, float] = {}        # conversation -> last kicked
        self._cv = threading.Condition()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.polished = 0
        self.polishing = False
        self.preempted = 0

    # --- lifecycle ------------------------------------------------------
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="summariser",
                                            daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._cv:
            self._cv.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def kick(self, conv_id: int) -> None:
        """A reply was just sent in `conv_id`: fold and (later) polish."""
        with self._cv:
            self._todo[conv_id] = time.monotonic()
            self._cv.notify_all()

    # --- work -----------------------------------------------------------
    def _loop(self) -> None:
        while not self._stop.is_set():
            with self._cv:
                while not self._todo and not self._stop.is_set():
                    self._cv.wait(timeout=5)
                if self._stop.is_set():
                    return
                conv_id = next(iter(self._todo))
                kicked = self._todo[conv_id]
            try:
                self.step(conv_id, kicked)
            except Exception:  # noqa: BLE001 — a background nicety never raises
                log.exception("summariser step failed")
                with self._cv:
                    self._todo.pop(conv_id, None)

    def step(self, conv_id: int, kicked: float | None = None) -> str:
        """One unit of work for `conv_id`. Returns what happened (for tests):
        "folded" (deterministic only), "waiting" (not idle yet), "polished",
        "preempted", "done"."""
        self._mgr.catch_up(conv_id)
        if not self._polish or not self._needs_polish(conv_id):
            with self._cv:
                self._todo.pop(conv_id, None)
            return "done"
        if not self._gate.idle() or self._quiet_for() < self._idle_s:
            self._stop.wait(self._poll)       # try again in a moment
            return "waiting"
        return self._polish_once(conv_id)

    def _quiet_for(self) -> float:
        return time.monotonic() - getattr(self._gate, "_last_end", 0.0)

    def _needs_polish(self, conv_id: int) -> bool:
        summ, _, covered, through = self._mgr.state(conv_id)
        if covered <= through:
            return False
        with self._sf() as s:
            n = s.execute(
                select(m.Message.id).where(
                    m.Message.conversation_id == conv_id,
                    m.Message.id > through, m.Message.id <= covered)
            ).all()
        return len(n) >= self._every

    def _polish_once(self, conv_id: int) -> str:
        _, gist, covered, through = self._mgr.state(conv_id)
        with self._sf() as s:
            rows = s.execute(
                select(m.Message.role, m.Message.text).where(
                    m.Message.conversation_id == conv_id,
                    m.Message.id > through, m.Message.id <= covered)
                .order_by(m.Message.id)).all()
        turns = "\n".join(f"{'user' if r == 'user' else 'IO'}: {t.strip()[:300]}"
                          for r, t in rows)[-3000:]
        seq = self._gate.seq
        t0 = time.monotonic()
        self._backend.set_interrupt(lambda: self._gate.interrupted(seq)
                                    or self._stop.is_set())
        self.polishing = True
        try:
            out = self._backend.summarize_chat(gist, turns)
        except ModelCallPreempted:
            self.preempted += 1
            log.info("gist polish yielded to a chat turn after %.2fs", time.monotonic() - t0)
            return "preempted"          # stays queued: retried at the next quiet moment
        except Exception:  # noqa: BLE001 — model down etc.: drop it, deterministic stays
            log.warning("gist polish failed", exc_info=True)
            with self._cv:
                self._todo.pop(conv_id, None)
            return "done"
        finally:
            self.polishing = False
        if self._gate.interrupted(seq):      # a turn started meanwhile: discard, requeue
            self.preempted += 1
            return "preempted"
        out = (out or "").strip().strip('"')
        if out:
            self._mgr.set_gist(conv_id, out[:400], covered)
            self.polished += 1
            log.info("gist polish done in %.2fs", time.monotonic() - t0)
        with self._cv:
            self._todo.pop(conv_id, None)
        return "polished"
