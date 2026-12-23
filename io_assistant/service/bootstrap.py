from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

from io_assistant.config import Config

__all__ = ["BootstrapError", "LINKS", "db_reachable", "installed_models", "resolve_installed", "ensure_database", "ensure_models", "ensure_ollama",
           "ensure_searxng", "ollama_reachable", "project_root"]


# Pages the launch screen may open (user clicks; the desktop browser does the
# fetching, never IO). Keyed so the page can't ask for an arbitrary URL.
LINKS = {
    "ollama": "https://ollama.com/download",
    "docker": "https://docs.docker.com/get-docker/",
}
_LINK_LABELS = {"ollama": "Get Ollama", "docker": "Get Docker"}

# Rough download sizes (Ollama reports none before a pull), for the button.
_APPROX_SIZE = {
    "qwen3:4b-instruct-2507-q4_K_M": "2.5 GB",
    "qwen2.5:7b": "4.7 GB",
    "qwen2.5:7b-instruct": "4.7 GB",
    "qwen3:8b": "5.2 GB",
    "nomic-embed-text": "274 MB",
}

# Tags Ollama's library publishes as the same weights (same digest, e.g.
# qwen2.5:7b == qwen2.5:7b-instruct, 845dbda0ea48). Either one satisfies the other.
_SAME_WEIGHTS = (("qwen2.5:7b", "qwen2.5:7b-instruct"),)


class BootstrapError(Exception):
    """A start-up failure the user can act on. `message` is the plain-text
    version (headless / fallback dialog); `payload()` is what the launch screen
    renders: a headline, an optional detail line, the models it can download,
    a typed-command fallback, an allow-listed link and whether Retry applies."""

    def __init__(self, message: str, *, kind: str = "error", headline: str = "",
                 detail: str = "", models: tuple[str, ...] = (), command: str = "",
                 link: str = "", retry: bool = True):
        super().__init__(message)
        self.message = message
        self.kind = kind
        self.headline = headline or message.split("\n")[0]
        self.detail = detail
        self.models = tuple(models)
        self.command = command
        self.link = link
        self.retry = retry

    def payload(self) -> dict:
        return {
            "kind": self.kind, "headline": self.headline, "detail": self.detail,
            "models": [{"name": m, "size": _APPROX_SIZE.get(m, "")} for m in self.models],
            "command": self.command,
            "link": ({"key": self.link, "label": _LINK_LABELS.get(self.link, "Open")}
                     if self.link in LINKS else None),
            "retry": self.retry,
        }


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
                "Docker isn't running. Start Docker, then reopen IO.",
                kind="docker", headline="Docker isn't running.",
                detail="IO keeps its memory in a local database that runs in Docker. "
                       "Start Docker, then try again.", link="docker")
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
                f"Couldn't start the database container.\n\n{detail}",
                kind="database", headline="The database didn't start.",
                detail=str(detail).strip()[-300:]) from e
        for _ in range(60):
            if db_reachable(config):
                break
            time.sleep(1)
        else:
            raise BootstrapError("The database container did not become ready.",
                                 kind="database", headline="The database isn't ready yet.",
                                 detail="Give it a moment, then try again.")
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
        if exe is None:
            raise BootstrapError(
                "Ollama isn't installed. Get it from ollama.com/download.",
                kind="install_ollama", headline="Ollama isn't installed.",
                detail="IO runs its model on this computer through Ollama. "
                       "Install it, then try again.", link="ollama")
        raise BootstrapError(
            "Ollama isn't running (sudo systemctl start ollama).",
            kind="ollama_stopped", headline="Ollama isn't running.",
            detail="It's a system service, so it needs to be started once.",
            command="sudo systemctl start ollama")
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
    raise BootstrapError("Ollama did not start.", kind="ollama_stopped",
                         headline="Ollama didn't start.",
                         detail="Try again in a moment.", command="ollama serve")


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


def _norm(name: str) -> str:
    return name if ":" in name else name + ":latest"


def installed_models(config: Config, timeout: float = 5.0) -> dict[str, str] | None:
    """{name: digest} from the local Ollama's /api/tags; None if it can't be
    read (the caller then lets the model load decide)."""
    try:
        import httpx

        r = httpx.get(config.backend.ollama_url.rstrip("/") + "/api/tags", timeout=timeout)
        r.raise_for_status()
        return {m["name"]: m.get("digest", "") for m in r.json().get("models", [])}
    except Exception:
        return None


def resolve_installed(name: str, installed: dict[str, str]) -> str | None:
    """The installed name that satisfies `name`: itself (":latest" implied) or
    a tag that is the same weights. Deterministic, no model call."""
    have = {_norm(n): n for n in installed}
    if _norm(name) in have:
        return have[_norm(name)]
    for group in _SAME_WEIGHTS:
        if name in group:
            for alt in group:
                if _norm(alt) in have:
                    return have[_norm(alt)]
    return None


def ensure_models(config: Config) -> None:
    """Launch readiness for the local model: Ollama up, the models present
    (a missing one raises a BootstrapError the launch screen turns into a
    Download button), then the instruct model LOADED (with the options every
    call uses), so the first message is answered at warm speed."""
    b = config.backend
    if b.provider == "anthropic" and b.embedder != "ollama":
        return
    ensure_ollama(config)
    if b.provider == "anthropic":
        return
    installed = installed_models(config)
    if installed is not None:
        need: list[str] = []
        have = resolve_installed(b.instruct_model, installed)
        if have:
            b.instruct_model = have      # an equivalent tag is installed: use it
        else:
            need.append(b.instruct_model)
        if b.embedder == "ollama" and not resolve_installed(b.embed_model, installed):
            need.append(b.embed_model)
        if need:
            raise _missing(need)
    from io_assistant.backend.local import LocalBackend, LocalBackendError

    try:
        LocalBackend(config).warm()
    except LocalBackendError as e:
        if "404" in str(e) or "not found" in str(e).lower():
            raise _missing([b.instruct_model]) from e
        raise BootstrapError(f"Couldn't load the local model: {e}", kind="model",
                             headline="The model didn't load.",
                             detail=str(e)[:300]) from e


def _missing(models: list[str]) -> BootstrapError:
    names = ", ".join(models)
    many = len(models) > 1
    cmds = "; ".join(f"ollama pull {m}" for m in models)
    return BootstrapError(
        f"The model{'s' if many else ''} {names} {'aren' if many else 'isn'}'t installed.\n"
        f"Run: {cmds}",
        kind="pull", models=tuple(models), command=cmds.replace("; ", " && "),
        headline=f"{names} {'aren' if many else 'isn'}'t installed yet.",
        detail="IO can download "
               + ("them" if many else "it")
               + " for you. It runs on this computer once it's here.")
