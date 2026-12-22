"""The face-analysis background job — low priority, one photo at a time.

Resource budget: a single daemon thread; it waits until no chat turn / model
call is running (`TurnGate`, with its grace period), sleeps `throttle` × the
time a photo took after each one (≈50% duty at the default 1.0), caps its CPU
threads at physical cores − 2, and drops the models from memory after a quiet
spell. Resumable and incremental: the `face_files` ledger keys each photo by
its content hash, so a restart only does new or changed photos. Nothing runs
unless the master switch is on and at least one folder is opted in."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from io_assistant.db import models as m
from io_assistant.faces import store
from io_assistant.faces.assets import FaceModelError, FaceModels

__all__ = ["FaceService"]

_PAGE = 500


class FaceService:
    def __init__(self, session_factory, cfg, *, gate=None, models: FaceModels | None = None,
                 engine_factory=None, poll_s: float = 5.0, release_after_s: float = 30.0):
        self._sf = session_factory
        self.cfg = cfg
        self._gate = gate
        self.models = models or FaceModels(cfg.models_dir)
        self._engine_factory = engine_factory or self._default_engine
        self._engine = None
        self._engine_used = 0.0
        self._poll = poll_s
        self._release_after = release_after_s
        self.lock = threading.RLock()          # serialises writes (worker vs. corrections)
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._paused = False
        self._cursor = 0
        self._since_merge = 0
        self._dl: dict = {"state": "idle", "done": 0, "total": 0, "error": None}
        self._current: str | None = None
        self._count_cache: tuple[float, dict] | None = None
        self.last_error: str | None = None

    # -- lifecycle -------------------------------------------------------------
    def start(self) -> None:
        """Start the worker thread. Cheap: it idles until the switch is on."""
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="io-faces", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None
        self._engine = None

    def wake(self) -> None:
        self._cursor = 0
        self._count_cache = None
        self._wake.set()

    def pause(self, on: bool = True) -> None:
        self._paused = on
        self.wake()

    @property
    def crops_dir(self) -> Path:
        return Path(self.cfg.crops_dir).expanduser()

    # -- models ----------------------------------------------------------------
    def _default_engine(self):
        from io_assistant.faces.engine import OpenCVFaceEngine
        return OpenCVFaceEngine(self.models.path("detector"), self.models.path("recognizer"), self.cfg)

    def download_models(self) -> bool:
        """Start the first-enable download in the background (idempotent)."""
        if self.models.ready():
            return False
        if self._dl["state"] == "downloading":
            return False
        self._dl = {"state": "downloading", "done": 0, "total": self.models.total_bytes(), "error": None}

        def run():
            def prog(done, total):
                self._dl.update(done=done, total=total)
            try:
                self.models.download(prog)
                self._dl = {"state": "idle", "done": 0, "total": 0, "error": None}
            except (FaceModelError, OSError) as e:
                self._dl = {"state": "error", "done": 0, "total": 0, "error": str(e)}
            self.wake()
        threading.Thread(target=run, name="io-faces-dl", daemon=True).start()
        return True

    # -- the loop --------------------------------------------------------------
    def _run(self) -> None:
        while not self._stop.is_set():
            idle = self._gate is None or self._gate.idle()
            if self._paused or not idle or not self.models.ready():
                self._maybe_release()
                self._stop.wait(0.5 if not idle else 1.0)
                continue
            t0 = time.perf_counter()
            try:
                worked = self.step()
            except Exception as e:  # pragma: no cover — the worker must not die
                self.last_error = f"{type(e).__name__}: {e}"[:300]
                worked = False
            if worked:
                self._stop.wait(max(0.0, (time.perf_counter() - t0) * self.cfg.throttle))
                continue
            self._finish_burst()
            self._maybe_release()
            self._wake.wait(self._poll)
            self._wake.clear()

    def _maybe_release(self) -> None:
        if self._engine is not None and time.monotonic() - self._engine_used > self._release_after:
            self._engine = None

    def _finish_burst(self) -> None:
        if self._since_merge:
            with self.lock, self._sf() as s:
                store.merge_pass(s, self.cfg)
                s.commit()
            self._since_merge = 0

    # -- one unit of work -------------------------------------------------------
    def _next_pending(self, s, roots: list[str]):
        ff = aliased(m.FaceFile)
        while True:
            rows = s.execute(
                select(m.FileNode)
                .outerjoin(ff, (ff.file_id == m.FileNode.id) & (ff.content_hash == m.FileNode.content_hash))
                .where(m.FileNode.kind == "file", m.FileNode.media_kind == "image",
                       m.FileNode.content_hash.is_not(None), m.FileNode.status != "missing",
                       ff.file_id.is_(None), m.FileNode.id > self._cursor)
                .order_by(m.FileNode.id).limit(_PAGE)).scalars().all()
            if not rows:
                return None
            for n in rows:
                self._cursor = n.id
                if any(store.under(n.path_key, r) for r in roots):
                    return n

    def step(self) -> bool:
        """Analyse the next pending photo. False when there is nothing to do."""
        with self._sf() as s:
            roots = store.active_roots(s)
            if not roots:
                return False
            node = self._next_pending(s, roots)
            if node is None:
                return False
            nid, path, chash, pkey = node.id, node.path, node.content_hash, node.path_key
        self._current = path
        try:
            if self._engine is None:
                self._engine = self._engine_factory()
            from io_assistant.faces.engine import Analysis
            err = None
            try:
                analysis = self._engine.analyse(Path(path))
            except Exception as e:                       # unreadable / unsupported (e.g. HEIC)
                analysis, err = Analysis(), f"{type(e).__name__}: {e}"[:200]
            self._engine_used = time.monotonic()
            with self.lock, self._sf() as s:
                n = s.get(m.FileNode, nid)
                roots = store.active_roots(s)
                # the file, its hash or the opt-in may have changed while we worked
                if n is None or n.content_hash != chash or not any(store.under(pkey, r) for r in roots):
                    return True
                store.ingest_file(s, n, analysis, self.cfg, self.crops_dir)
                if err:
                    s.get(m.FaceFile, nid).error = err
                self._since_merge += len(analysis.faces)
                if self._since_merge >= self.cfg.merge_every:
                    store.merge_pass(s, self.cfg)
                    self._since_merge = 0
                s.commit()
        finally:
            self._current = None
        return True

    # -- actions used by the routes -----------------------------------------------
    def set_enabled(self, on: bool) -> None:
        with self.lock, self._sf() as s:
            store.set_enabled(s, on)
            s.commit()
        if on:
            self.download_models()
        self.wake()

    def add_folder(self, path) -> None:
        with self.lock, self._sf() as s:
            store.add_folder(s, path)
            s.commit()
        self.wake()

    def remove_folder(self, path) -> int:
        with self.lock, self._sf() as s:
            n = store.remove_folder(s, path, self.crops_dir)
            s.commit()
        self.wake()
        return n

    def delete_all(self) -> dict:
        with self.lock, self._sf() as s:
            out = store.delete_all(s, self.crops_dir)
            s.commit()
        self._since_merge = 0
        self._count_cache = None
        return out

    def reconcile(self) -> int:
        with self.lock, self._sf() as s:
            n = store.reconcile_crops(s, self.crops_dir)
            for (cid,) in s.execute(select(m.FaceCluster.id)).all():
                store._recompute(s, cid)
            s.commit()
        return n

    # -- progress ---------------------------------------------------------------
    def _counts(self, s, roots) -> dict:
        now = time.monotonic()
        if self._count_cache and now - self._count_cache[0] < 5:
            return self._count_cache[1]
        ff = aliased(m.FaceFile)
        total = done = 0
        for pkey, ledger in s.execute(
                select(m.FileNode.path_key, ff.file_id)
                .outerjoin(ff, (ff.file_id == m.FileNode.id) & (ff.content_hash == m.FileNode.content_hash))
                .where(m.FileNode.kind == "file", m.FileNode.media_kind == "image",
                       m.FileNode.content_hash.is_not(None))):
            if any(store.under(pkey, r) for r in roots):
                total += 1
                done += ledger is not None
        out = {"photos": total, "analysed": done}
        self._count_cache = (now, out)
        return out

    def status(self) -> dict:
        with self._sf() as s:
            enabled = store.is_enabled(s)
            fl = store.folders(s)
            roots = [f.path_key for f in fl] if enabled else []
            counts = self._counts(s, roots) if roots else {"photos": 0, "analysed": 0}
            faces = s.execute(select(func.count()).select_from(m.Face)).scalar_one()
            groups = s.execute(select(func.count()).select_from(m.FaceCluster)
                               .where(m.FaceCluster.n_faces >= self.cfg.min_group_faces,
                                      ~m.FaceCluster.hidden)).scalar_one()
            named = s.execute(select(func.count()).select_from(m.FaceCluster)
                              .where(m.FaceCluster.person_id.is_not(None))).scalar_one()
            folder_rows = [{"path": f.path, "enabled_at": f.enabled_at.isoformat() if f.enabled_at else None}
                           for f in fl]
        ready = self.models.ready()
        if not enabled:
            state = "off"
        elif self._dl["state"] == "downloading":
            state = "downloading"
        elif self._dl["state"] == "error" and not ready:
            state = "error"
        elif not roots:
            state = "no_folders"
        elif self._paused:
            state = "paused"
        elif counts["analysed"] >= counts["photos"]:
            state = "idle"
        elif self._gate is not None and not self._gate.idle():
            state = "waiting"          # a chat turn is running; the job yields to it
        else:
            state = "running"
        return {
            "enabled": enabled, "state": state, "paused": self._paused,
            "models": {"ready": ready, "download": dict(self._dl),
                       "download_mb": round(sum(a.size for a in self.models._assets.values()) / 1e6, 1)},
            "folders": folder_rows, **counts, "pending": counts["photos"] - counts["analysed"],
            "faces": faces, "groups": groups, "named": named,
            "current": Path(self._current).name if self._current else None,
            "error": self.last_error,
        }
