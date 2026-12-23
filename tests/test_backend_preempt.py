"""A background model call yields at once when a chat turn starts — even while
the model is still silently evaluating the prompt (no stream line to poll)."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from io_assistant.backend.interface import ModelCallPreempted
from io_assistant.backend.local import LocalBackend


def _server(first_byte_delay):
    closed = threading.Event()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            time.sleep(first_byte_delay)               # the silent prompt evaluation
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                for w in ("a ", "short ", "gist"):
                    self.wfile.write((json.dumps({"message": {"content": w}}) + "\n").encode())
                    self.wfile.flush()
                self.wfile.write((json.dumps({"message": {"content": ""}, "done": True}) + "\n").encode())
            except (BrokenPipeError, ConnectionResetError):
                closed.set()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, closed


@pytest.fixture
def backend(config):
    srvs = []

    def make(delay):
        srv, closed = _server(delay)
        srvs.append(srv)
        config.backend.ollama_url = f"http://127.0.0.1:{srv.server_address[1]}"
        return LocalBackend(config)

    yield make
    for s in srvs:
        s.shutdown()


def test_yields_during_a_silent_prompt_evaluation(backend):
    b = backend(2.0)
    flag = {"stop": False}
    b.set_interrupt(lambda: flag["stop"])
    threading.Timer(0.2, lambda: flag.update(stop=True)).start()
    t0 = time.monotonic()
    with pytest.raises(ModelCallPreempted):
        b.summarize_chat("", "you: hi")
    assert time.monotonic() - t0 < 0.8            # not the 2 s the server needed


def test_completes_when_nothing_interrupts(backend):
    b = backend(0.05)
    b.set_interrupt(lambda: False)
    assert b.summarize_chat("", "you: hi") == "a short gist"


def test_refuses_to_start_when_a_turn_is_already_running(backend):
    b = backend(0.0)
    b.set_interrupt(lambda: True)
    with pytest.raises(ModelCallPreempted):
        b.summarize_chat("", "x")
