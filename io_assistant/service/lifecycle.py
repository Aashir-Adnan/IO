"""Concurrent startup and shutdown.

Startup: the window opens at once on a waiting screen while the independent
dependencies (database container + migrations, Ollama, SearXNG) come up side
by side. Shutdown: every background worker is signalled together and joined
against ONE shared deadline, instead of each stop() waiting its own timeout in
turn (5 workers × 2 s worst case before this).
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Iterable

__all__ = ["run_concurrently", "stop_concurrently"]

Report = Callable[[str, str], None]


def run_concurrently(tasks: dict[str, Callable[[], None]], *,
                     optional: Iterable[str] = (),
                     report: Report | None = None) -> None:
    """Run independent startup steps in parallel and wait for all of them.

    `report(name, state)` gets "start", then "done" or "failed", per step.
    A failure in a required step is re-raised (the first one to fail); a
    failure in an `optional` step is only reported.
    """
    optional = set(optional)
    say = report or (lambda _n, _s: None)
    first_error: BaseException | None = None

    def wrap(name: str, fn: Callable[[], None]) -> None:
        say(name, "start")
        try:
            fn()
        except BaseException:
            say(name, "failed")
            raise
        say(name, "done")

    with ThreadPoolExecutor(max_workers=max(1, len(tasks)),
                            thread_name_prefix="io-boot") as pool:
        futures = {pool.submit(wrap, n, fn): n for n, fn in tasks.items()}
        for fut in as_completed(futures):
            err = fut.exception()
            if err is not None and futures[fut] not in optional and first_error is None:
                first_error = err
    if first_error is not None:
        raise first_error


def stop_concurrently(stops: Iterable[Callable[[], None]], *,
                      timeout: float = 2.0) -> None:
    """Call every stop() at the same time; return once all finish or the
    shared deadline passes. Never raises: shutdown must always complete."""
    def safe(fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception:  # noqa: BLE001 — a stuck/broken worker can't block exit
            pass

    threads = [threading.Thread(target=safe, args=(fn,), daemon=True,
                                name="io-stop") for fn in stops]
    for t in threads:
        t.start()
    deadline = time.monotonic() + timeout
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))
