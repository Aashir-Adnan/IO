"""Stop during a model call: the Ollama request is aborted at once (so the GPU
stops), in the chat path and in the agent path."""
import os
import threading
import time

import pytest

from io_assistant import cancel
from io_assistant.backend.local import LocalBackend
from tests.test_backend_preempt import _server


def _fds() -> int:
    return len(os.listdir("/proc/self/fd"))


@pytest.fixture
def backend(config):
    srvs = []

    def make(delay):
        srv, closed = _server(delay)
        srvs.append(srv)
        config.backend.ollama_url = f"http://127.0.0.1:{srv.server_address[1]}"
        return LocalBackend(config), closed

    yield make
    for s in srvs:
        s.shutdown()


def _stop_soon(tok, after=0.2):
    threading.Timer(after, tok.cancel).start()


@pytest.mark.parametrize("call", ["chat", "agent"])
def test_stop_aborts_a_silent_model_call_fast(backend, call):
    b, _ = backend(3.0)                      # the server is "evaluating the prompt"
    tok = cancel.CancelToken()
    before = _fds()
    t0 = time.monotonic()
    with cancel.scope(tok):
        _stop_soon(tok)
        with pytest.raises(cancel.TurnCancelled):
            if call == "chat":
                b.summarize_chat("", "you: hi")
            else:
                b.agent_step([{"role": "user", "content": "hi"}], [])
    assert time.monotonic() - t0 < 0.8       # not the 3 s the server needed
    time.sleep(0.1)
    assert threading.active_count() < 20 and _fds() <= before + 1


def test_a_call_after_the_stop_never_starts(backend):
    b, _ = backend(0.0)
    tok = cancel.CancelToken()
    tok.cancel()
    with cancel.scope(tok), pytest.raises(cancel.TurnCancelled):
        b.summarize_chat("", "x")

