"""User-initiated model download for the launch screen.

The user clicks "Download" on the can't-start screen; this asks the LOCAL
Ollama (config.backend.ollama_url) to pull the model — Ollama itself contacts
its own registry. IO only ever calls that localhost URL and sends nothing about
the user (rules/local-first.md, case 14). No model call: progress and errors
are fixed templates, classified by keyword, not phrased by a model.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Callable

import httpx

__all__ = ["ModelPuller", "classify_error", "fmt_bytes"]

_MIN_PUSH_S = 0.15       # throttle UI updates; state changes always go out


def fmt_bytes(n: float) -> str:
    n = float(n or 0)
    if n >= 1e9:
        return f"{n / 1e9:.1f} GB"
    return f"{n / 1e6:.0f} MB"


def classify_error(text: str) -> str:
    t = (text or "").lower()
    if any(k in t for k in ("no space", "enospc", "disk full", "not enough space",
                            "insufficient space", "disk quota")):
        return "disk"
    if "file does not exist" in t or "pull access denied" in t or (
            "manifest" in t and "not found" in t):
        return "not_found"
    if any(k in t for k in ("dial tcp", "no such host", "timeout", "timed out", "tls",
                            "connection refused", "connection reset", "unreachable",
                            "eof", "network", "lookup ", "temporary failure")):
        return "network"
    return "failed"


_MESSAGES = {
    "disk": "There isn't enough free disk space for this model. Free some up, then try again.",
    "network": "The download couldn't reach the model library. Check your connection, then try again.",
    "not_found": "The model library doesn't have that model. Check the name in config.toml.",
    "ollama_down": "Ollama stopped responding. Make sure it's running, then try again.",
    "failed": "The download failed.",
}


class _Cancelled(Exception):
    pass


class ModelPuller:
    def __init__(self, ollama_url: str, *, on_update: Callable[[dict], None],
                 on_finish: Callable[[dict], None] | None = None,
                 min_push_s: float = _MIN_PUSH_S):
        self._min_push = min_push_s
        self._base = ollama_url.rstrip("/")
        self._on_update = on_update
        self._on_finish = on_finish
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self._resp: httpx.Response | None = None
        self.state: dict = {"state": "idle"}

    @property
    def running(self) -> bool:
        t = self._thread
        return bool(t and t.is_alive())

    def start(self, models: list[str]) -> bool:
        with self._lock:
            if self.running or not models:
                return False
            self._cancel.clear()
            self._thread = threading.Thread(
                target=self._run, args=(list(models),), daemon=True, name="io-model-pull")
            self._thread.start()
            return True

    def cancel(self) -> None:
        self._cancel.set()
        resp = self._resp
        if resp is not None:
            try:
                resp.close()          # Ollama stops on disconnect and keeps the
            except Exception:         # partial layers, so a retry resumes
                pass

    # ── internals ──
    def _push(self, **kw) -> None:
        self.state = {"state": "pulling", "model": "", "index": 1, "count": 1,
                      "completed": 0, "total": 0, "percent": 0, "message": "",
                      "error": "", **kw}
        self._on_update(dict(self.state))

    def _run(self, models: list[str]) -> None:
        try:
            for i, m in enumerate(models, 1):
                self._pull_one(m, i, len(models))
            self._push(state="done", model=models[-1], index=len(models),
                       count=len(models), percent=100)
        except _Cancelled:
            self._push(state="cancelled", message="Download paused. It picks up where it left off.")
        except _PullFailed as e:
            self._error(classify_error(str(e)), str(e))
        except httpx.ConnectError:
            self._error("ollama_down", "")
        except httpx.HTTPError as e:
            self._error("network" if isinstance(e, httpx.TimeoutException) else "ollama_down", str(e))
        except Exception as e:  # noqa: BLE001
            self._error("failed", str(e))
        finally:
            if self._on_finish:
                self._on_finish(dict(self.state))

    def _error(self, code: str, detail: str) -> None:
        msg = _MESSAGES.get(code, _MESSAGES["failed"])
        if code == "failed" and detail:
            msg = f"{msg} {detail.strip()[:200]}"
        self._push(state="error", error=code, message=msg,
                   **{k: self.state.get(k) for k in ("model", "index", "count")
                      if self.state.get(k)})

    def _pull_one(self, model: str, index: int, count: int) -> None:
        layers: dict[str, list[float]] = {}     # digest -> [completed, total]
        best = 0.0
        last_push = 0.0
        self._push(model=model, index=index, count=count, message="Starting")
        timeout = httpx.Timeout(10.0, read=120.0)
        with httpx.Client(timeout=timeout) as client:
            with client.stream("POST", self._base + "/api/pull",
                               json={"model": model, "name": model, "stream": True}) as resp:
                self._resp = resp
                try:
                    if resp.status_code != 200:
                        resp.read()
                        raise _PullFailed(_error_text(resp))
                    for line in resp.iter_lines():
                        if self._cancel.is_set():
                            raise _Cancelled()
                        if not line.strip():
                            continue
                        try:
                            msg = json.loads(line)
                        except ValueError:
                            continue
                        if msg.get("error"):
                            raise _PullFailed(str(msg["error"]))
                        d = msg.get("digest")
                        if d and msg.get("total"):
                            layers[d] = [float(msg.get("completed") or 0), float(msg["total"])]
                        total = sum(t for _, t in layers.values())
                        done = sum(c for c, _ in layers.values())
                        pct = int(100 * done / total) if total else 0
                        best = max(best, pct)
                        now = time.monotonic()
                        if msg.get("status") == "success":
                            break
                        if now - last_push >= self._min_push or pct >= 100:
                            last_push = now
                            self._push(model=model, index=index, count=count,
                                       completed=int(done), total=int(total),
                                       percent=int(best), message=str(msg.get("status") or ""))
                    if self._cancel.is_set():
                        raise _Cancelled()
                except httpx.HTTPError:
                    if self._cancel.is_set():
                        raise _Cancelled() from None
                    raise
                finally:
                    self._resp = None


class _PullFailed(Exception):
    pass


def _error_text(resp: httpx.Response) -> str:
    try:
        return str(resp.json().get("error") or resp.text)
    except Exception:
        return resp.text or f"HTTP {resp.status_code}"
