"""The "Hey IO" listener: opens the microphone only while IO is running, only
when the user's switch is on, and never while IO itself is using or playing
audio. Audio stays in a small in-memory ring (a few seconds); nothing is
recorded, written, sent or logged but counts.

States: off | needs_download | downloading | listening | paused | unavailable.
The page keeps it honest by holding it ("mic", "tts", "call") while it records
or speaks (holds are tied to the page's socket, so a crash releases them).
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from io_assistant.config import Config
from io_assistant.service import ui_prefs
from io_assistant.wake.assets import ConfirmModel, ConfirmModelError
from io_assistant.wake.detector import WakeDetector
from io_assistant.wake.features import FRAME
from io_assistant.wake.head import load_head
from io_assistant.wake.source import AudioSource, MicSource, MicUnavailable
from io_assistant.wake.verify import Verifier, WhisperVerifier

__all__ = ["WakeService"]

log = logging.getLogger("io.wake")

_RING = 16000 * 4            # seconds of audio kept in memory
_CONFIRM_AFTER = 4           # frames to wait after a trigger so the phrase end is in
_CLIP = int(16000 * 2.4)     # what the confirm step listens to
_RESUME_MUTE = 8             # frames to ignore after resuming (TTS tail, echoes)
_WAKE_MUTE = 40              # frames to ignore after a wake (the command is coming)


class WakeService:
    def __init__(self, config: Config, *, prefs_path: str | Path, source: AudioSource | None = None,
                 verifier: Verifier | None = None, head=None, threaded: bool = True):
        self._cfg = config.wake
        self._prefs_path = Path(prefs_path)
        self._source = source if source is not None else MicSource()
        self._model = ConfirmModel(self._cfg.models_dir)
        self._verifier = verifier if verifier is not None else (
            WhisperVerifier(self._model, threads=self._cfg.threads,
                            idle_unload_s=self._cfg.idle_unload_s) if self._cfg.confirm else None)
        self._head = head
        self._detector: WakeDetector | None = None
        self._threaded = threaded
        self._lock = threading.RLock()
        self._holds: set[tuple[str, str]] = set()
        self._subs: list[Callable[[dict], None]] = []
        self._running = False
        self._unavailable: str | None = None
        self._dl: dict | None = None
        self._dl_error: str | None = None
        self._q: queue.Queue = queue.Queue(maxsize=150)
        self._worker: threading.Thread | None = None
        self._stop = threading.Event()
        self._ring = np.zeros(0, np.int16)
        self._total = 0                    # samples fed into the ring since the mic opened
        self._hit_at: int | None = None    # where the last confirmed wake sits in that count
        self._takeover_until = 0.0         # don't reopen the mic while the page is starting its own
        self._plock = threading.Lock()
        self._due: int | None = None
        self._pending_at = 0
        self._mute = 0
        self.stats = {"triggers": 0, "confirmed": 0}

    # ── state ───────────────────────────────────────────────────────────
    def _prefs(self) -> dict:
        return ui_prefs.load(self._prefs_path)

    def enabled(self) -> bool:
        return self._cfg.enabled and bool(self._prefs()["wake_enabled"])

    def _ready(self) -> bool:
        return self._verifier is None or self._verifier.ready()

    def state(self) -> dict:
        with self._lock:
            p = self._prefs()
            if not self._cfg.enabled:
                st, reason = "off", "turned off in config.toml"
            elif not p["wake_enabled"]:
                st, reason = "off", None
            elif self._dl is not None:
                st, reason = "downloading", None
            elif not self._ready():
                st, reason = "needs_download", self._dl_error
            elif self._running and self._holds:
                st, reason = "paused", None
            elif self._running:
                st, reason = "listening", None
            elif self._unavailable:
                st, reason = "unavailable", self._unavailable
            else:
                st, reason = ("paused", None) if self._holds else ("off", None)
            out = {"type": "state", "state": st, "reason": reason,
                   "enabled": bool(p["wake_enabled"]) and self._cfg.enabled,
                   "intro_seen": bool(p["wake_intro_seen"]),
                   "holds": sorted({r for _o, r in self._holds}),
                   "silence_ms": self._cfg.silence_ms,
                   "stats": dict(self.stats)}      # counts only, since launch
            if self._dl is not None:
                out["download"] = dict(self._dl)
            elif not self._ready():
                out["download"] = {"bytes": self._model.total_bytes()}
            return out

    def subscribe(self, fn: Callable[[dict], None]) -> Callable[[], None]:
        with self._lock:
            self._subs.append(fn)

        def off():
            with self._lock:
                if fn in self._subs:
                    self._subs.remove(fn)
        return off

    def _emit(self, ev: dict) -> None:
        for fn in list(self._subs):
            try:
                fn(ev)
            except Exception:  # noqa: BLE001 — a dead socket must not stop the listener
                pass

    def _changed(self) -> None:
        self._emit(self.state())

    # ── lifecycle ───────────────────────────────────────────────────────
    def start(self) -> None:
        """Called once when the service starts (window open)."""
        self._stop.clear()
        if self._threaded and (self._worker is None or not self._worker.is_alive()):
            self._worker = threading.Thread(target=self._loop, name="io-wake", daemon=True)
            self._worker.start()
        self.reconcile()

    def stop(self) -> None:
        """Window closing: release the microphone at once."""
        self._stop.set()
        with self._lock:
            self._close_source()
        if self._worker is not None:
            self._worker.join(timeout=1.0)

    def _close_source(self) -> None:
        if self._running:
            try:
                self._source.stop()
            finally:
                self._running = False
                log.info("wake: microphone released")

    def reconcile(self) -> None:
        """Open or close the microphone so it matches switch + holds + readiness."""
        with self._lock:
            want = (self.enabled() and self._ready() and not self._holds and not self._stop.is_set()
                    and time.monotonic() >= self._takeover_until)
            if want and not self._running:
                if self._head is None:
                    self._head = load_head()
                if self._detector is None:
                    self._detector = WakeDetector(self._head, threshold=self._cfg.threshold)
                else:
                    self._detector.reset()      # keeps what it learned about the room's noise
                self._ring = np.zeros(0, np.int16)
                self._total, self._hit_at = 0, None
                self._due = None
                try:
                    self._source.start(self.feed)
                    self._running, self._unavailable = True, None
                    log.info("wake: listening")
                except MicUnavailable as e:
                    self._unavailable = str(e)
                    log.info("wake: off (%s)", e)
            elif not want and self._running:
                self._close_source()
            elif not want:
                self._unavailable = None if not self.enabled() else self._unavailable
        self._changed()

    # ── the user's controls ─────────────────────────────────────────────
    def set_enabled(self, on: bool) -> dict:
        cur = self._prefs()
        cur["wake_enabled"] = bool(on)
        ui_prefs.save(self._prefs_path, cur)
        self._unavailable = None
        self.reconcile()
        return self.state()

    def mark_intro_seen(self) -> dict:
        cur = self._prefs()
        cur["wake_intro_seen"] = True
        ui_prefs.save(self._prefs_path, cur)
        self._changed()
        return self.state()

    def hold(self, owner: str, reason: str) -> None:
        with self._lock:
            self._holds.add((owner, reason))
        self.reconcile()

    def release(self, owner: str, reason: str) -> None:
        with self._lock:
            self._holds.discard((owner, reason))
            if not self._holds:
                self._mute = _RESUME_MUTE
        self.reconcile()

    def drop_owner(self, owner: str) -> None:
        with self._lock:
            self._holds = {h for h in self._holds if h[0] != owner}
            if not self._holds:
                self._mute = _RESUME_MUTE
        self.reconcile()

    def takeover(self) -> bytes:
        """The page is about to record the spoken command itself. Hand over the
        audio heard since the wake phrase (so "Hey IO, pull up my work folder"
        in one breath loses nothing), and let go of the microphone. int16, 16 kHz,
        in memory only; one shot."""
        with self._plock, self._lock:
            while True:                              # frames still waiting in the queue
                try:
                    c = self._q.get_nowait()
                except queue.Empty:
                    break
                self._ring = np.concatenate([self._ring, c])[-_RING:]
                self._total += len(c)
            pre = b""
            if self._hit_at is not None and self._running:
                n = min(len(self._ring), max(0, self._total - self._hit_at))
                pre = self._ring[len(self._ring) - n:].astype(np.int16).tobytes() if n else b""
            self._hit_at = None
            self._takeover_until = time.monotonic() + 5.0
            self._close_source()
        self._changed()
        return pre

    # ── one-time confirm-model download ─────────────────────────────────
    def download(self) -> dict:
        with self._lock:
            if self._dl is not None or self._ready():
                return self.state()
            self._dl, self._dl_error = {"done": 0, "total": self._model.total_bytes()}, None

        def run():
            def prog(d, t):
                self._dl = {"done": d, "total": t}
                self._changed()
            try:
                self._model.download(prog)
            except ConfirmModelError as e:
                self._dl_error = str(e)
            finally:
                self._dl = None
                self.reconcile()
        threading.Thread(target=run, name="io-wake-dl", daemon=True).start()
        return self.state()

    # ── audio path ──────────────────────────────────────────────────────
    def feed(self, chunk: np.ndarray) -> None:
        """Microphone callback (any thread)."""
        if self._threaded:
            try:
                self._q.put_nowait(chunk)
            except queue.Full:
                pass                      # falling behind: drop audio, never block
        else:
            self.process(chunk)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                chunk = self._q.get(timeout=1.0)
            except queue.Empty:
                if self._verifier is not None:
                    self._verifier.maybe_unload()
                continue
            self.process(chunk)

    def process(self, chunk: np.ndarray) -> None:
        with self._plock:
            self._process(chunk)

    def _process(self, chunk: np.ndarray) -> None:
        det = self._detector
        if det is None or not self._running:
            return
        self._ring = np.concatenate([self._ring, chunk])[-_RING:]
        self._total += len(chunk)
        before = det.frame
        hits = det.feed(chunk)
        advanced = det.frame - before
        if self._mute > 0:
            self._mute = max(0, self._mute - advanced)
            self._due = None
            return
        if hits and self._due is None:
            self._due = hits[0].frame + _CONFIRM_AFTER
            self._pending_at = self._total - (det.frame - hits[0].frame) * FRAME
            self.stats["triggers"] += 1
        if self._due is not None and det.frame >= self._due:
            self._due = None
            clip = self._ring[-_CLIP:]
            if self._verifier is None or self._verifier.confirm(clip):
                self.stats["confirmed"] += 1
                self._hit_at = self._pending_at
                self._mute = _WAKE_MUTE
                det.reset()
                log.info("wake: heard it")
                self._emit({"type": "wake", "at": time.time()})
