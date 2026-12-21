from __future__ import annotations

import contextlib
import os
import queue
import threading
from pathlib import Path

__all__ = ["IndexQueue"]

_STOP = object()


class IndexQueue:
    """Single-thread background file indexer for the service (resource budget:
    concurrency 1, on demand)."""

    def __init__(self, session_factory, indexer, gate):
        self._sf = session_factory
        self._indexer = indexer
        self._gate = gate
        self._q: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        # Held for the whole of each index job. `forget` takes it so a delete
        # never interleaves with an index write (that deadlocked Postgres).
        self._job_lock = threading.Lock()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        if self._thread is None:
            return
        self._q.put(_STOP)
        self._thread.join(timeout=timeout)
        self._thread = None

    def enqueue(self, path: str) -> None:
        self._q.put(str(path))

    def enqueue_many(self, paths) -> None:
        for p in paths:
            self._q.put(str(p))

    @contextlib.contextmanager
    def exclusive(self):
        """Block until no index job is running, and keep the worker out."""
        with self._job_lock:
            yield

    def discard_under(self, root_key: str, *, key) -> int:
        """Drop queued paths at or beneath `root_key` (compared via `key`)."""
        prefix = root_key.rstrip(os.sep) + os.sep
        dropped = 0
        with self._q.mutex:
            kept = []
            for item in self._q.queue:
                k = key(item) if item is not _STOP else None
                if k is not None and (k == root_key or k.startswith(prefix)):
                    dropped += 1
                else:
                    kept.append(item)
            self._q.queue.clear()
            self._q.queue.extend(kept)
            self._q.unfinished_tasks -= dropped
        return dropped

    def depth(self) -> int:
        return self._q.qsize()

    def _run(self) -> None:
        while True:
            item = self._q.get()
            if item is _STOP:
                return
            try:
                with self._job_lock:
                    self._index_one(Path(item))
            except Exception:  # pragma: no cover - worker must not die
                pass

    def _index_one(self, path: Path) -> None:
        session = self._sf()
        try:
            self._indexer.index_path(session, path, gate=self._gate)
            session.commit()
        finally:
            session.close()
