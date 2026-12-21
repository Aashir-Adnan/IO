"""A chat turn never waits behind an import batch: a turn that starts while
the import's model call runs aborts it (the batch stays pending and is retried
once the turn is over). Still one local model call at a time."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sqlalchemy import select

from io_assistant.backend.interface import ModelCallPreempted
from io_assistant.db import models as m
from io_assistant.importer.staging import (
    BackendUnavailable, create_job, extract_batch, next_pending_batch)
from io_assistant.importer.worker import ImportWorker, TurnGate
from io_assistant.models_domain import ExtractionResult
from tests.conftest import requires_db
from tests.test_importer_staging import _export


def test_gate_counts_turns_so_a_call_can_tell_one_started():
    gate = TurnGate(grace_s=0)
    since = gate.seq
    assert not gate.interrupted(since)
    with gate.busy():
        assert gate.interrupted(since)
    assert gate.interrupted(since)              # it started after the call did
    assert not gate.interrupted(gate.seq)


def test_extract_batch_passes_a_preemption_through():
    class B:
        def extract(self, *a, **k):
            raise ModelCallPreempted("chat turn")
    with pytest.raises(ModelCallPreempted):
        extract_batch(B(), "- I live in Lahore", None)


class PreemptOnce:
    """The first call is interrupted by a chat turn mid-flight."""

    def __init__(self, gate):
        self.gate = gate
        self.calls = 0
        self.interrupt = None

    def set_interrupt(self, fn):
        self.interrupt = fn

    def extract(self, text, now, *, context=None):
        self.calls += 1
        if self.calls == 1:
            with self.gate.busy():               # the user sends a message
                assert self.interrupt()           # ...the call sees it at once
                raise ModelCallPreempted("chat turn")
        assert not self.interrupt()
        return ExtractionResult()


@requires_db
def test_worker_retries_a_preempted_batch_without_counting_it(db):
    gate = TurnGate(grace_s=0)
    backend = PreemptOnce(gate)
    job = create_job(db, _export("I live in Lahore."), "x")
    db.commit = db.flush                          # keep the test transaction
    w = ImportWorker(lambda: _NoClose(db), backend, gate)
    b = next_pending_batch(db, job.id)

    assert w.step() is True
    assert next_pending_batch(db, job.id).id == b.id    # untouched, still pending
    j = db.get(m.ImportJob, job.id)
    assert j.status == "running" and (j.model_calls or 0) == 0

    assert w.step() is True                              # retried after the turn
    assert db.execute(select(m.ImportBatch.status)
                      .where(m.ImportBatch.id == b.id)).scalar_one() == "done"
    assert backend.calls == 2


class _NoClose:
    def __init__(self, s):
        self.s = s

    def __enter__(self):
        return self.s

    def __exit__(self, *a):
        return False


# --- LocalBackend: a cancellable call against a slow, streaming "Ollama" -------

class _SlowOllama(BaseHTTPRequestHandler):
    chunks = 25            # 25 × 0.2 s = 5 s for the full answer
    disconnected = threading.Event()

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["stream"] is True
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        try:
            for i in range(self.chunks):
                piece = "{}" if i == 0 else ""
                self.wfile.write((json.dumps({"message": {"content": piece},
                                              "done": i == self.chunks - 1}) + "\n").encode())
                self.wfile.flush()
                time.sleep(0.2)
        except (BrokenPipeError, ConnectionResetError):
            type(self).disconnected.set()


@pytest.fixture
def slow_ollama(config):
    _SlowOllama.disconnected.clear()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _SlowOllama)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    config.backend.ollama_url = f"http://127.0.0.1:{srv.server_port}"
    yield config
    srv.shutdown()


def test_local_backend_aborts_the_call_when_a_turn_starts(slow_ollama):
    from io_assistant.backend.local import LocalBackend

    b = LocalBackend(slow_ollama)
    t0 = time.monotonic()
    b.set_interrupt(lambda: time.monotonic() - t0 > 0.5)
    with pytest.raises(ModelCallPreempted):
        b.extract("- I live in Lahore", __import__("datetime").datetime.now())
    assert time.monotonic() - t0 < 1.5            # not the 5 s the answer takes
    assert _SlowOllama.disconnected.wait(2)         # Ollama sees the client go


def test_local_backend_streams_the_whole_answer_when_left_alone(slow_ollama):
    from io_assistant.backend.local import LocalBackend

    _SlowOllama.chunks = 3
    try:
        b = LocalBackend(slow_ollama)
        b.set_interrupt(lambda: False)
        assert b.extract("- I live in Lahore",
                         __import__("datetime").datetime.now()) == ExtractionResult()
    finally:
        _SlowOllama.chunks = 25
