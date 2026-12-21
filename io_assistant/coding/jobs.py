"""Run one Claude Code handoff at a time, in the background.

A job: worktree + branch → release IO's chat model → `claude -p …` in its own
process group, stdout folded into a `JobView` (and kept on disk) → IO commits
the result, takes the diff stat → the coding model is unloaded and IO's model
warmed again. Cancel = SIGTERM to the group (SIGKILL after 5 s); the wall
limit is `[coding].max_minutes`. Merge only on request, via `gitops.merge`.

Jobs live in memory; the branch and worktree stay on disk across restarts.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping

from io_assistant.coding import gitops
from io_assistant.coding.events import JobView, apply_event
from io_assistant.coding.launch import build_launch, detect_commands
from io_assistant.config import CodingConfig

__all__ = ["HandoffManager", "Job", "Busy", "INSTALL_HINT"]

INSTALL_HINT = ("Claude Code isn't installed (IO doesn't bundle it). Install it with "
                "`curl -fsSL https://claude.ai/install.sh | bash` — or "
                "`npm install -g @anthropic-ai/claude-code` — then ask again.")

RUNNING = "running"
TERMINAL = {"done", "failed", "cancelled", "timeout", "merged", "discarded"}


class Busy(RuntimeError):
    def __init__(self, job: "Job"):
        super().__init__(f"a handoff is already running on {job.project.name}")
        self.job = job


@dataclass
class Job:
    id: str
    project: Path
    work: str
    wt: gitops.Worktree
    view: JobView
    status: str = RUNNING
    started: float = field(default_factory=time.time)
    ended: float | None = None
    diff: gitops.DiffStat | None = None
    commit: str | None = None
    error: str = ""
    proc: subprocess.Popen | None = None
    done_evt: threading.Event = field(default_factory=threading.Event)
    _stop_reason: str | None = None

    def elapsed(self) -> float:
        return (self.ended or time.time()) - self.started

    def summary(self) -> str:
        return self.error or self.view.result or self.view.last_text or ""

    def snapshot(self) -> dict:
        v = self.view
        return {
            "id": self.id, "status": self.status, "project": self.project.name,
            "project_path": str(self.project), "work": self.work,
            "branch": self.wt.branch, "worktree": str(self.wt.path),
            "step": v.step, "files_touched": list(v.files_touched),
            "tool_calls": v.tool_calls, "denied": v.denied, "model": v.model,
            "sandbox": v.sandbox, "elapsed_s": round(self.elapsed(), 1),
            "summary": self.summary(), "commit": self.commit,
            "diff": (None if self.diff is None else
                     {"files": self.diff.files, "insertions": self.diff.insertions,
                      "deletions": self.diff.deletions, "text": self.diff.text}),
        }


def _ollama_unload(base_url: str, model: str) -> Callable[[], None]:
    def unload():
        import httpx
        try:
            httpx.post(base_url.rstrip("/") + "/api/generate",
                       json={"model": model, "keep_alive": 0}, timeout=10)
        except httpx.HTTPError:
            pass
    return unload


class HandoffManager:
    def __init__(self, cfg: CodingConfig, backend=None, *,
                 unload: Callable[[], None] | None = None,
                 base_env: Mapping[str, str] | None = None,
                 warm_async: bool = True):
        self.cfg = cfg
        self._backend = backend
        self._unload = unload or (None if cfg.real_claude
                                  else _ollama_unload(cfg.base_url, cfg.model))
        self._base_env = dict(base_env if base_env is not None else os.environ)
        self._warm_async = warm_async
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []
        self._lock = threading.Lock()
        self.root = Path(cfg.data_dir).expanduser()

    # --- queries ---------------------------------------------------------
    def unavailable(self) -> str | None:
        if shutil.which(self.cfg.claude_bin, path=self._base_env.get("PATH")) is None \
                and shutil.which(self.cfg.claude_bin) is None:
            return INSTALL_HINT
        return None

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def latest(self) -> Job | None:
        return self._jobs[self._order[-1]] if self._order else None

    def active(self) -> Job | None:
        j = self.latest()
        return j if j is not None and j.status == RUNNING else None

    def jobs(self) -> list[Job]:
        return [self._jobs[i] for i in reversed(self._order)]

    def wait(self, job_id: str, timeout: float | None = None) -> bool:
        j = self._jobs.get(job_id)
        return bool(j and j.done_evt.wait(timeout))

    # --- start -----------------------------------------------------------
    def start(self, project: Path, work: str) -> Job:
        with self._lock:
            if (a := self.active()) is not None:
                raise Busy(a)
            project = Path(project)
            wt = gitops.create_worktree(project, gitops.slug(work), self.root / "worktrees")
            job = Job(id=secrets.token_hex(4), project=project, work=work, wt=wt,
                      view=JobView(cwd=str(wt.path)))
            self._jobs[job.id] = job
            self._order.append(job.id)
        threading.Thread(target=self._run, args=(job,), daemon=True,
                         name=f"handoff-{job.id}").start()
        return job

    def _run(self, job: Job) -> None:
        jobs_dir = self.root / "jobs"
        jobs_dir.mkdir(parents=True, exist_ok=True)
        settings_path = jobs_dir / f"{job.id}.settings.json"
        la = build_launch(self.cfg, job.work, job.wt.path, detect_commands(job.wt.path),
                          settings_path=settings_path, base_env=self._base_env)
        settings_path.write_text(json.dumps(la.settings, indent=1))
        self._release()
        timer = threading.Timer(self.cfg.max_minutes * 60, self._stop, args=(job, "timeout"))
        timer.daemon = True
        try:
            with open(jobs_dir / f"{job.id}.jsonl", "w") as log:
                job.proc = subprocess.Popen(
                    la.argv, cwd=job.wt.path, env=la.env, stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                    start_new_session=True)
                if job._stop_reason:      # cancelled before it started
                    os.killpg(job.proc.pid, signal.SIGTERM)
                timer.start()
                for line in job.proc.stdout:
                    log.write(line)
                    log.flush()
                    try:
                        apply_event(job.view, json.loads(line))
                    except ValueError:
                        pass                        # a stderr line (warnings)
                rc = job.proc.wait()
        except OSError as e:
            rc, job.error = -1, f"Couldn't start Claude Code: {e}"
        finally:
            timer.cancel()
        self._finish(job, rc)

    def _finish(self, job: Job, rc: int) -> None:
        try:
            job.commit = gitops.commit_all(job.wt.path, f"IO handoff: {job.work}")
            job.diff = gitops.diff_stat(job.wt.path, job.wt.base)
        except gitops.GitError as e:
            job.error = job.error or f"git: {e}"
        if job._stop_reason:
            job.status = job._stop_reason
        elif rc == 0 and job.view.ok is not False and not job.error:
            job.status = "done"
        else:
            job.status = "failed"
            if not job.summary():
                job.error = f"Claude Code exited with code {rc}."
        job.view.step = {"done": "Finished", "failed": "Failed", "cancelled": "Cancelled",
                         "timeout": "Stopped: time limit"}.get(job.status, job.view.step)
        job.ended = time.time()
        self._restore()
        job.done_evt.set()

    # --- resources -------------------------------------------------------
    def _release(self) -> None:
        rel = getattr(self._backend, "release", None)
        if callable(rel):
            rel()

    def _restore(self) -> None:
        if self._unload is not None:
            self._unload()
        warm = getattr(self._backend, "warm", None)
        if not callable(warm):
            return

        def go():
            try:
                warm()
            except Exception:  # noqa: BLE001 — a cold first reply is fine
                pass
        if self._warm_async:
            threading.Thread(target=go, daemon=True).start()
        else:
            go()

    # --- control ---------------------------------------------------------
    def _stop(self, job: Job, reason: str) -> bool:
        p = job.proc
        if job.status != RUNNING or job._stop_reason or (p is not None and p.poll() is not None):
            return False
        job._stop_reason = reason
        if p is None:                 # not spawned yet: _run kills it on spawn
            return True
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except ProcessLookupError:
            return True
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        return True

    def cancel(self, job_id: str) -> bool:
        j = self._jobs.get(job_id)
        return bool(j) and self._stop(j, "cancelled")

    def merge(self, job_id: str) -> gitops.MergeOutcome:
        j = self._jobs.get(job_id)
        if j is None:
            return gitops.MergeOutcome(False, "I don't know that handoff.")
        if j.status != "done":
            return gitops.MergeOutcome(False, f"That handoff is {j.status}; only a finished "
                                              "one can be merged.")
        if not j.commit:
            return gitops.MergeOutcome(False, "That handoff made no changes — nothing to merge.")
        out = gitops.merge(j.project, j.wt)
        if out.ok:
            j.status = "merged"
        return out
