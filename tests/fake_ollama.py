"""A tiny real HTTP server speaking the slice of Ollama's API that startup
touches (/api/version, /api/tags, /api/pull streaming). Tests point
config.backend.ollama_url at it — a real local socket, not a mock of IO."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeOllama:
    def __init__(self, installed=(), pull_script=None, step_delay=0.0):
        # installed: [(name, digest)]; pull_script: {model: [line dict | "HTTP 500"]}
        self.installed = list(installed)
        self.pull_script = pull_script or {}
        self.step_delay = step_delay
        self.pulls: list[dict] = []
        self.closed_early = threading.Event()
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, code, obj):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/api/version":
                    return self._json(200, {"version": "0.0-fake"})
                if self.path == "/api/tags":
                    return self._json(200, {"models": [
                        {"name": n, "model": n, "digest": d, "size": 1}
                        for n, d in outer.installed]})
                self._json(404, {"error": "nope"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                if self.path != "/api/pull":
                    return self._json(404, {"error": "nope"})
                model = body.get("model") or body.get("name")
                outer.pulls.append(body)
                script = outer.pull_script.get(model, [{"status": "success"}])
                if script and script[0] == "HTTP 500":
                    return self._json(500, {"error": "boom"})
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                try:
                    for line in script:
                        self.wfile.write((json.dumps(line) + "\n").encode())
                        self.wfile.flush()
                        time.sleep(outer.step_delay)
                    if script and script[-1].get("status") == "success":
                        outer.installed.append((model, "sha256:fake"))
                except (BrokenPipeError, ConnectionResetError):
                    outer.closed_early.set()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def layer(done, total, digest="sha256:aaa"):
    return {"status": f"pulling {digest[:12]}", "digest": digest,
            "total": total, "completed": done}
