"""Per-turn cancellation (the Stop button).

One CancelToken per chat turn, held in a ContextVar so every layer a turn
passes through (orchestrator, agent loop, Drive, mail, web, the model call)
can `check()` it without threading an argument through. Deterministic: no
model call decides anything here.

- `check()` raises TurnCancelled at a safe point. TurnCancelled is a
  BaseException on purpose: the many `except Exception` fallbacks must not
  swallow a stop and carry on; `finally` blocks still run and close things.
- `on_cancel(fn)` registers a closer (close an HTTP client, shut a socket)
  for the duration of a blocking call, so a stop interrupts it at once
  instead of after its timeout.
- `note(text)` records what had already happened, for the "Stopped" reply.
"""
from __future__ import annotations

import contextlib
import contextvars
import socket
import threading
import time

__all__ = ["CancelToken", "abort_httpx", "TurnCancelled", "TurnRegistry", "check", "current",
           "is_set", "note", "on_cancel", "scope", "sleep"]


class TurnCancelled(BaseException):
    """The user pressed Stop. Never swallowed by `except Exception`."""


class CancelToken:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._closers: list = []
        self.notes: list[str] = []

    def is_set(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> bool:
        """True the first time; a second click finds it already stopped."""
        with self._lock:
            if self._event.is_set():
                return False
            self._event.set()
            closers = list(self._closers)
        for fn in closers:
            try:
                fn()
            except Exception:  # noqa: BLE001 — a closer must not stop the others
                pass
        return True

    def check(self) -> None:
        if self._event.is_set():
            raise TurnCancelled()

    def wait(self, seconds: float) -> None:
        """Sleep, but wake at once on a stop (raises TurnCancelled)."""
        if self._event.wait(seconds):
            raise TurnCancelled()

    @contextlib.contextmanager
    def on_cancel(self, fn):
        with self._lock:
            fired = self._event.is_set()
            if not fired:
                self._closers.append(fn)
        if fired:
            fn()
        try:
            yield
        finally:
            with self._lock:
                if fn in self._closers:
                    self._closers.remove(fn)


current: contextvars.ContextVar[CancelToken | None] = contextvars.ContextVar(
    "io_turn_cancel", default=None)


def check() -> None:
    tok = current.get()
    if tok is not None:
        tok.check()


def is_set() -> bool:
    tok = current.get()
    return tok is not None and tok.is_set()


def note(text: str) -> None:
    tok = current.get()
    if tok is not None:
        tok.notes.append(text)


def sleep(seconds: float) -> None:
    tok = current.get()
    if tok is None:
        time.sleep(seconds)
    else:
        tok.wait(seconds)


@contextlib.contextmanager
def on_cancel(fn):
    tok = current.get()
    if tok is None:
        yield
    else:
        with tok.on_cancel(fn):
            yield


@contextlib.contextmanager
def scope(token: CancelToken):
    reset = current.set(token)
    try:
        yield token
    finally:
        current.reset(reset)


class TurnRegistry:
    """The turns running now (one user, normally one). `stop()` cancels all."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._live: set[CancelToken] = set()

    @contextlib.contextmanager
    def turn(self):
        tok = CancelToken()
        with self._lock:
            self._live.add(tok)
        try:
            with scope(tok):
                yield tok
        finally:
            with self._lock:
                self._live.discard(tok)

    def running(self) -> bool:
        with self._lock:
            return bool(self._live)

    def stop(self) -> int:
        """How many turns this call stopped (0 after a finish or a 2nd click)."""
        with self._lock:
            live = list(self._live)
        return sum(1 for t in live if t.cancel())


def stopped_text(notes: list[str] | None = None) -> str:
    """The chat's "Stopped" line, by template (no model call): what was
    already done, so nothing is claimed that did not happen."""
    if notes is None:
        tok = current.get()
        notes = tok.notes if tok is not None else []
    if not notes:
        return "Stopped. Nothing was changed."
    return "Stopped.\n\n" + "\n".join(f"- {n}" for n in notes) + "\n\nNothing else was done."


def abort_httpx(client) -> None:
    """Cut an httpx.Client's open connections from another thread. close()
    alone does not wake a thread blocked in recv; shutting the socket does
    (httpcore internals, so best effort, then close())."""
    try:
        for conn in list(client._transport._pool.connections):
            stream = getattr(getattr(conn, "_connection", None), "_network_stream", None)
            sock = stream.get_extra_info("socket") if stream is not None else None
            if sock is not None:
                sock.shutdown(socket.SHUT_RDWR)
    except Exception:  # noqa: BLE001
        pass
    client.close()
