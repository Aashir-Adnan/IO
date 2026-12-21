from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

from io_assistant.config import Config

__all__ = ["BootstrapError", "db_reachable", "ensure_database", "ensure_models", "ensure_ollama",
           "ensure_searxng", "ollama_reachable", "project_root"]


class BootstrapError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def project_root() -> Path:
    """Where the bundled data lives — the one-dir bundle when frozen, else the
    repo root."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[2]


def _dsn(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://")


def db_reachable(config: Config, timeout: float = 1.0) -> bool:
    try:
        import psycopg

        with psycopg.connect(_dsn(config.database_url),
                             connect_timeout=max(1, int(timeout))):
            return True
    except Exception:
        return False


def _alembic_upgrade(config: Config) -> None:
    from alembic import command
    from alembic.config import Config as AlembicConfig

    root = project_root()
    cfg = AlembicConfig(str(root / "alembic.ini"))
    cfg.set_main_option(
        "script_location", str(root / "io_assistant" / "db" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", config.database_url)
    command.upgrade(cfg, "head")


def ensure_database(config: Config, *, start_container: bool = True) -> None:
    """Make the database reachable and migrated. Raises BootstrapError with a
    user-facing message on any failure the user can act on."""
    if not db_reachable(config):
        if not start_container:
            raise BootstrapError("The database is not reachable.")
        if shutil.which("docker") is None:
            raise BootstrapError(
                "Docker Desktop isn't running. Start Docker Desktop, then "
                "reopen IO.")
        compose = project_root() / "docker-compose.yml"
        try:
            subprocess.run(
                # --no-recreate: started from another checkout (a worktree, a
                # scratch clone) the bind-mount paths differ, and a plain `up`
                # would recreate the user's running container under them.
                ["docker", "compose", "-p", "io", "-f", str(compose),
                 "up", "-d", "--no-recreate", "db"],
                check=True, capture_output=True, text=True, timeout=180)
        except Exception as e:  # noqa: BLE001
            detail = getattr(e, "stderr", "") or str(e)
            raise BootstrapError(
                f"Couldn't start the database container.\n\n{detail}") from e
        for _ in range(60):
            if db_reachable(config):
                break
            time.sleep(1)
        else:
            raise BootstrapError("The database container did not become ready.")
    _alembic_upgrade(config)


# ── dependencies started alongside the database (lifecycle.run_concurrently) ──

def ollama_reachable(config: Config, timeout: float = 1.0) -> bool:
    try:
        import httpx

        return httpx.get(config.backend.ollama_url.rstrip("/") + "/api/version",
                         timeout=timeout).status_code == 200
    except Exception:
        return False


def _ollama_is_system_service() -> bool:
    """A systemd ollama.service is the user's to start (needs root): don't
    spawn a second, unmanaged server beside it."""
    try:
        r = subprocess.run(["systemctl", "list-unit-files", "ollama.service"],
                           capture_output=True, text=True, timeout=3)
        return "ollama.service" in r.stdout
    except Exception:
        return False


def ensure_ollama(config: Config, *, wait_s: float = 15) -> None:
    """Make the local model server reachable when the backend needs it. Only
    ever 127.0.0.1 (config.backend.ollama_url). Spawned with the light-profile
    budget (rules/resource-budget.md). Failure is non-fatal: IO opens and the
    model answers once Ollama is up."""
    b = config.backend
    if b.provider == "anthropic" and b.embedder != "ollama":
        return
    if ollama_reachable(config):
        return
    exe = shutil.which("ollama")
    if exe is None or _ollama_is_system_service():
        raise BootstrapError("Ollama isn't running (sudo systemctl start ollama).")
    import os

    env = dict(os.environ, OLLAMA_MAX_LOADED_MODELS="1", OLLAMA_NUM_PARALLEL="1")
    subprocess.Popen([exe, "serve"], env=env, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if ollama_reachable(config):
            return
        time.sleep(0.25)
    raise BootstrapError("Ollama did not start.")


def ensure_searxng(config: Config) -> None:
    """IO's own SearXNG container, only when web answers are on."""
    w = config.web
    if not (w.enabled and w.provider == "searxng"):
        return
    if shutil.which("docker") is None:
        raise BootstrapError("Docker isn't available for web search.")
    compose = project_root() / "docker-compose.yml"
    subprocess.run(["docker", "compose", "-p", "io", "-f", str(compose),
                    "up", "-d", "--no-recreate", "searxng"],
                   check=True, capture_output=True, text=True, timeout=180)


def ensure_models(config: Config) -> None:
    """Launch readiness for the local model: Ollama up, then the instruct
    model LOADED (with the options every call uses), so the first message is
    answered at warm speed. A missing model is explained, not hidden."""
    b = config.backend
    if b.provider == "anthropic" and b.embedder != "ollama":
        return
    ensure_ollama(config)
    if b.provider == "anthropic":
        return
    from io_assistant.backend.local import LocalBackend, LocalBackendError

    try:
        LocalBackend(config).warm()
    except LocalBackendError as e:
        if "404" in str(e) or "not found" in str(e).lower():
            raise BootstrapError(
                f"The model {b.instruct_model} isn't installed.\n"
                f"Run: ollama pull {b.instruct_model}") from e
        raise BootstrapError(f"Couldn't load the local model: {e}") from e
