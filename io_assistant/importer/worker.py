"""The import background job: one extraction call at a time, out of the way.

Resource budget: a single daemon thread with one model call in flight at a
time. Before each call it waits until no chat turn is running (`TurnGate`) and
the last one ended a moment ago. A turn that starts while a batch's call runs
preempts it: the backend closes the streaming request (Ollama stops), the
batch stays pending and is retried after the turn — so a chat turn never
queues behind an import batch. Progress is in the
database after every batch: a restart picks up the next pending batch.
A batch whose job was cancelled while its call ran is discarded."""
from __future__ import annotations

import contextlib
import threading
import time
from datetime import datetime, timezone

from sqlalchemy import select, update

from io_assistant.backend.interface import ModelCallPreempted
from io_assistant.db import models as m
from io_assistant.importer.staging import (
    BackendUnavailable, _batch_now, batch_names, _batch_text, extract_batch, next_pending_batch,
    record_batch,
)

__all__ = ["ImportWorker", "TurnGate"]


class TurnGate:
    """Counts interactive turns in flight; the import worker yields to them."""

    def __init__(self, grace_s: float = 1.5):
        self._active = 0
        self._last_end = 0.0
        self.seq = 0            # turns started so far: a call compares against it
        self._lock = threading.Lock()
        self.grace_s = grace_s

    @contextlib.contextmanager
    def busy(self):
        with self._lock:
            self._active += 1
            self.seq += 1
        try:
            yield
        finally:
            with self._lock:
                self._active -= 1
                self._last_end = time.monotonic()

    def interrupted(self, since: int) -> bool:
        """A turn started since `since` (a `seq` read before the call)."""
        with self._lock:
            return self.seq != since

    def idle(self) -> bool:
        with self._lock:
            return self._active == 0 and time.monotonic() - self._last_end >= self.grace_s


class ImportWorker:
    def __init__(self, session_factory, backend, gate: TurnGate | None = None,
                 *, poll_s: float = 5.0):
        self._sf = session_factory
        self._backend = backend
        self._gate = gate or TurnGate()
        self._poll = poll_s
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._since = self._gate.seq
        if hasattr(backend, "set_interrupt"):   # LocalBackend: abortable calls
            backend.set_interrupt(lambda: self._gate.interrupted(self._since))

    # -- lifecycle ------------------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        with self._sf() as s:             # a restart retries jobs paused by a dead backend
            s.execute(update(m.ImportJob).where(m.ImportJob.status == "paused")
                      .values(status="running", error=None))
            s.commit()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="io-import", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def wake(self) -> None:
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            if not self._gate.idle():
                self._stop.wait(0.25)
                continue
            try:
                worked = self.step()
            except Exception:  # pragma: no cover — the worker must not die
                worked = False
            if not worked:
                self._wake.wait(self._poll)
                self._wake.clear()

    # -- one unit of work ---------------------------------------------------------------
    def step(self) -> bool:
        """Extract the next pending batch of the oldest running job.
        Returns False when there was nothing to do."""
        with self._sf() as s:
            job = s.execute(select(m.ImportJob).where(m.ImportJob.status == "running")
                            .order_by(m.ImportJob.id).limit(1)).scalars().first()
            if job is None:
                return False
            batch = next_pending_batch(s, job.id)
            if batch is None:                     # all done: settle the status
                job.status = "ready"
                s.commit()
                return True
            job_id, batch_id = job.id, batch.id
            text = _batch_text(batch)
            now = _batch_now(batch, job.created_at or datetime.now(timezone.utc))
            names = batch_names(s, job, batch)
        self._since = self._gate.seq
        try:
            dump, calls, err = extract_batch(self._backend, text, now, names=names)   # no DB held
        except ModelCallPreempted:
            return True                           # batch stays pending; retried after the turn
        except BackendUnavailable as e:
            with self._sf() as s:
                job = s.get(m.ImportJob, job_id)
                if job is not None and job.status == "running":
                    job.status = "paused"
                    job.error = f"the model isn't reachable ({e}); it will retry when IO restarts, or press Resume"
                    s.commit()
            return True
        with self._sf() as s:
            job = s.get(m.ImportJob, job_id)
            batch = s.get(m.ImportBatch, batch_id)
            if job is None or batch is None or job.status != "running" or batch.status != "pending":
                return True                       # cancelled meanwhile: drop it
            record_batch(s, job, batch, dump, calls, err)
            s.commit()
        return True
