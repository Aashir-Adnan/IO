"""Concurrent startup / shutdown helpers (io_assistant/service/lifecycle.py)."""
import threading
import time

import pytest

from io_assistant.service.lifecycle import run_concurrently, stop_concurrently


def _sleeper(secs, log=None, name=None):
    def go():
        time.sleep(secs)
        if log is not None:
            log.append(name)
    return go


def test_run_concurrently_overlaps_independent_steps():
    log = []
    t0 = time.perf_counter()
    run_concurrently({"a": _sleeper(0.4, log, "a"), "b": _sleeper(0.4, log, "b"),
                      "c": _sleeper(0.4, log, "c")})
    assert time.perf_counter() - t0 < 0.8          # not 1.2 s back to back
    assert sorted(log) == ["a", "b", "c"]


def test_run_concurrently_reports_each_step():
    seen = []
    lock = threading.Lock()

    def report(name, state):
        with lock:
            seen.append((name, state))

    run_concurrently({"db": _sleeper(0.05), "ollama": _sleeper(0.01)}, report=report)
    assert ("db", "start") in seen and ("db", "done") in seen
    assert ("ollama", "start") in seen and ("ollama", "done") in seen


def test_run_concurrently_raises_the_failure():
    class Boom(Exception):
        pass

    def bad():
        raise Boom("database did not come up")

    with pytest.raises(Boom, match="database did not come up"):
        run_concurrently({"ok": _sleeper(0.05), "db": bad})


def test_optional_step_failure_is_reported_not_raised():
    seen = []

    def bad():
        raise RuntimeError("ollama down")

    run_concurrently({"db": _sleeper(0.01), "ollama": bad},
                     optional={"ollama"}, report=lambda n, s: seen.append((n, s)))
    assert ("ollama", "failed") in seen


def test_stop_concurrently_shares_one_deadline():
    stops = [_sleeper(0.4) for _ in range(5)]
    t0 = time.perf_counter()
    stop_concurrently(stops, timeout=2.0)
    assert time.perf_counter() - t0 < 0.9          # ~0.4 s, not 2.0 s


def test_stop_concurrently_gives_up_at_the_deadline():
    t0 = time.perf_counter()
    stop_concurrently([_sleeper(5.0), _sleeper(0.05)], timeout=0.3)
    assert time.perf_counter() - t0 < 0.8


def test_stop_concurrently_swallows_errors():
    def bad():
        raise RuntimeError("already stopped")

    ran = []
    stop_concurrently([bad, lambda: ran.append(1)], timeout=1.0)
    assert ran == [1]
