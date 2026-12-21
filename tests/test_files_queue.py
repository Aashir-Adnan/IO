"""IndexQueue: forget must be able to exclude the worker and drop queued paths."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from io_assistant.files.queue import IndexQueue


class _SlowIndexer:
    def __init__(self):
        self.started = threading.Event()
        self.seen: list[Path] = []

    def index_path(self, session, path, *, gate):
        self.started.set()
        time.sleep(0.2)
        self.seen.append(path)


class _NullSession:
    def commit(self): ...
    def close(self): ...


def test_discard_under_drops_only_queued_paths_beneath_root(tmp_path):
    q = IndexQueue(_NullSession, _SlowIndexer(), gate=None)   # not started
    root = tmp_path / "root"
    q.enqueue_many([root / "a.txt", root / "sub" / "b.txt", tmp_path / "other.txt",
                    tmp_path / "rootish.txt"])
    assert q.discard_under(str(root), key=str) == 2
    assert q.depth() == 2


def test_exclusive_waits_for_the_running_job(tmp_path):
    idx = _SlowIndexer()
    q = IndexQueue(_NullSession, idx, gate=None)
    q.start()
    try:
        q.enqueue(tmp_path / "a.txt")
        assert idx.started.wait(2)
        with q.exclusive():
            assert idx.seen == [tmp_path / "a.txt"]   # job finished before we got in
    finally:
        q.stop()
