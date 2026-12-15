"""HTTP routes for importing ChatGPT / Claude / Gemini exports (Account →
Import). The upload is parsed and prefiltered in the request; extraction runs
in the ImportWorker; preview / commit / undo are plain DB work."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select

from io_assistant.db import models as m
from io_assistant.importer.help import HELP, PROMPT
from io_assistant.importer.parsers import ImportFormatError, load_export, parse_text
from io_assistant.importer.safezip import MAX_UPLOAD, ExportTooLarge
from io_assistant.importer.staging import (
    commit_job, create_job, job_summary, preview, undo_job,
)
from io_assistant.importer.worker import ImportWorker
from io_assistant.resolve.resolver import EntityResolver

__all__ = ["register"]


class TextIn(BaseModel):
    text: str
    name: str = "pasted text"


MAX_TEXT = 2_000_000


class CommitIn(BaseModel):
    excluded: list[str] = []
    picked: list[str] | None = None
    include_sensitive: bool = False


def make_import_backend(config):
    """Imports always run on the local model (config [importer].model, else
    the instruct model), even when chat uses the Anthropic backend: a whole
    history of someone's chats never leaves the machine."""
    from io_assistant.backend.local import LocalBackend

    return LocalBackend(config, model=config.importer.model or None)


def register(app: FastAPI, factory, orchestrator, config, *, gate, start: bool,
             backend=None) -> ImportWorker:
    backend = backend or make_import_backend(config)
    embedder = getattr(orchestrator, "_embedder", None)
    worker = ImportWorker(factory, backend, gate)
    app.state.import_worker = worker
    if start and backend is not None:
        worker.start()
        app.state.stoppers.append(worker.stop)
    gate_threshold = config.resolver.confidence_gate_threshold

    def _job(s, job_id: int) -> m.ImportJob:
        job = s.get(m.ImportJob, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="no such import")
        return job

    @app.get("/import/help")
    def import_help():
        return {"services": HELP, "prompt": PROMPT}

    @app.get("/imports")
    def imports_list():
        with factory() as s:
            jobs = s.execute(select(m.ImportJob).order_by(m.ImportJob.id.desc()).limit(20)).scalars()
            return {"jobs": [job_summary(j) for j in jobs]}

    @app.post("/import")
    def import_upload(file: UploadFile):
        fd, tmp = tempfile.mkstemp(prefix="io-import-", suffix=Path(file.filename or "x").suffix[:8])
        try:
            size = 0
            with os.fdopen(fd, "wb") as out:
                while chunk := file.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise HTTPException(status_code=413, detail="the export is over 2 GB")
                    out.write(chunk)
            try:
                exp = load_export(tmp)
            except ExportTooLarge as e:
                raise HTTPException(status_code=413, detail=str(e))
            except ImportFormatError as e:
                raise HTTPException(status_code=400, detail=str(e))
            return _start(exp, Path(file.filename or "export").name)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def _start(exp, name: str) -> dict:
        with factory() as s:
            busy = s.execute(select(m.ImportJob.id).where(
                m.ImportJob.status.in_(("running", "paused")))).first()
            if busy:
                raise HTTPException(status_code=409,
                                    detail="another import is still running; cancel it or wait")
            job = create_job(s, exp, name)
            s.commit()
            out = job_summary(job)
        worker.wake()
        return out

    @app.post("/import/text")
    def import_text(body: TextIn):
        """Approach A: what an assistant wrote about the user, pasted in."""
        if len(body.text) > MAX_TEXT:
            raise HTTPException(status_code=413, detail="that text is over 2 MB")
        exp = parse_text(body.text)
        if not exp.conversations[0].turns:
            raise HTTPException(status_code=400, detail="there's no text to read")
        return _start(exp, body.name[:200])

    @app.get("/import/{job_id}")
    def import_status(job_id: int):
        with factory() as s:
            return job_summary(_job(s, job_id))

    @app.post("/import/{job_id}/cancel")
    def import_cancel(job_id: int):
        with factory() as s:
            job = _job(s, job_id)
            if job.status not in ("running", "paused", "ready"):
                raise HTTPException(status_code=409, detail=f"import is {job.status}")
            job.status = "cancelled"
            s.commit()
            return job_summary(job)

    @app.post("/import/{job_id}/resume")
    def import_resume(job_id: int):
        with factory() as s:
            job = _job(s, job_id)
            if job.status != "paused":
                raise HTTPException(status_code=409, detail=f"import is {job.status}")
            job.status, job.error = "running", None
            s.commit()
            out = job_summary(job)
        worker.wake()
        return out

    @app.get("/import/{job_id}/preview")
    def import_preview(job_id: int):
        with factory() as s:
            job = _job(s, job_id)
            if job.status not in ("ready", "committed", "undone"):
                raise HTTPException(status_code=409, detail=f"import is {job.status}")
            resolver = EntityResolver(s, embedder, config.resolver)
            return preview(s, job, resolver, confidence_gate=gate_threshold)

    @app.post("/import/{job_id}/commit")
    def import_commit(job_id: int, body: CommitIn):
        with factory() as s:
            job = _job(s, job_id)
            if job.status != "ready":
                raise HTTPException(status_code=409, detail=f"import is {job.status}")
            resolver = EntityResolver(s, embedder, config.resolver)
            with gate.busy():          # the worker stays off the model meanwhile
                commit_job(s, job, embedder, resolver, confidence_gate=gate_threshold,
                           excluded=body.excluded, picked=body.picked,
                           include_sensitive=body.include_sensitive)
            s.commit()
            out = job_summary(job)
        poke = getattr(getattr(app.state, "sync", None), "poke", None)
        if poke is not None:
            poke()
        return out

    @app.post("/import/{job_id}/undo")
    def import_undo(job_id: int):
        with factory() as s:
            job = _job(s, job_id)
            if job.status != "committed":
                raise HTTPException(status_code=409, detail=f"import is {job.status}")
            undo_job(s, job)
            s.commit()
            out = job_summary(job)
        poke = getattr(getattr(app.state, "sync", None), "poke", None)
        if poke is not None:
            poke()
        return out

    return worker
