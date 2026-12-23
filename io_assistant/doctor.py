from __future__ import annotations

import importlib.util
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from io_assistant.config import Config, whisper_model_for

__all__ = ["Check", "run_checks", "format_report"]


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


def _check_postgres(config: Config) -> Check:
    from sqlalchemy import create_engine, text

    try:
        eng = create_engine(config.database_url)
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        return Check("PostgreSQL", True, config.database_url.split("@")[-1])
    except Exception as e:  # noqa: BLE001
        return Check("PostgreSQL", False, str(e)[:120])


def _check_pgvector(config: Config) -> Check:
    from sqlalchemy import create_engine, text

    try:
        eng = create_engine(config.database_url)
        with eng.connect() as conn:
            n = conn.execute(
                text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")
            ).scalar()
        return Check("pgvector", bool(n), "installed" if n else "extension missing")
    except Exception as e:  # noqa: BLE001
        return Check("pgvector", False, str(e)[:120])


def _ollama_tags(config: Config) -> list[str]:
    import httpx

    url = config.backend.ollama_url.rstrip("/") + "/api/tags"
    data = httpx.get(url, timeout=3).json()
    return [m.get("name", "") for m in data.get("models", [])]


def _check_backend(config: Config) -> Check:
    provider = config.backend.provider
    if provider in ("anthropic", "hybrid"):
        has = bool(
            os.environ.get("ANTHROPIC_API_KEY")
            or os.environ.get("ANTHROPIC_AUTH_TOKEN")
        )
        return Check(
            "backend",
            has,
            f"{provider}: credential present" if has
            else f"{provider}: set ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN",
        )
    try:
        tags = _ollama_tags(config)
    except Exception as e:  # noqa: BLE001
        return Check("backend", False, f"local: Ollama unreachable ({str(e)[:60]})")
    want = config.backend.instruct_model
    ok = any(t.startswith(want) for t in tags)
    return Check("backend", ok, f"local: {want} {'present' if ok else 'not pulled'}")


def _builtin_ready(config: Config) -> tuple[bool, str]:
    """(usable, detail) for the in-process embedder without loading the model."""
    if importlib.util.find_spec("fastembed") is None:
        return False, "fastembed not installed"
    cache = Path(os.path.expanduser(config.backend.models_dir))
    cached = cache.is_dir() and any(cache.iterdir())
    return True, "model cached" if cached else (
        "model downloads on first use (~520 MB); run `io doctor --fetch-embedder`")


def fetch_embedder(config: Config) -> str:
    """Download/load the built-in model now; returns a status line."""
    from io_assistant.backend.embed_builtin import BuiltinEmbedder

    BuiltinEmbedder(config).embed(["warm up"])
    return "built-in embedder ready"


def _check_embeddings(config: Config) -> Check:
    mode = config.backend.embedder
    want = config.backend.embed_model
    if mode != "builtin":
        try:
            tags = _ollama_tags(config)
            if any(t.startswith(want) for t in tags):
                return Check("embeddings", True, f"ollama: {want} present")
            ollama_note = f"ollama up but {want} not pulled"
        except Exception as e:  # noqa: BLE001
            ollama_note = f"Ollama unreachable ({str(e)[:40]})"
        if mode == "ollama":
            return Check("embeddings", False, ollama_note)
    else:
        ollama_note = "ollama not used"
    ok, detail = _builtin_ready(config)
    return Check("embeddings", ok, f"built-in: {detail} ({ollama_note})")


def _check_whisper(config: Config) -> Check:
    if importlib.util.find_spec("faster_whisper") is None:
        return Check("Whisper", False, "faster-whisper not installed")
    return Check(
        "Whisper", True, f"faster-whisper ({whisper_model_for(config.backend.profile)})"
    )


def fetch_voice(config: Config) -> str:
    """Download the Kokoro voice now (what the installers' voice step runs)."""
    from io_assistant.speak.kokoro_assets import KokoroAssets

    assets = KokoroAssets(config.voice.kokoro_dir)
    if assets.ready():
        return "Voice already downloaded."
    assets.download(lambda done, total, name: None)
    return "Voice ready." if assets.ready() else "Voice download did not complete."


def fetch_wake(config: Config) -> str:
    """Download the "Hey IO" confirm model now (~78 MB; installers' optional step)."""
    from io_assistant.wake.assets import ConfirmModel

    m = ConfirmModel(config.wake.models_dir)
    if m.ready():
        return "Hey IO speech check already downloaded."
    m.download()
    return "Hey IO speech check ready." if m.ready() else "Hey IO download did not complete."


def _check_voice(config: Config) -> Check:
    if importlib.util.find_spec("kokoro_onnx") is None:
        return Check("Voice (Kokoro)", False, "kokoro-onnx not installed")
    from io_assistant.speak.kokoro_assets import KokoroAssets

    assets = KokoroAssets(config.voice.kokoro_dir)
    if not assets.ready():
        return Check("Voice (Kokoro)", False,
                     f"not downloaded yet (~{round(assets.total_bytes() / 1e6)} MB; Settings → Voice has the button)")
    return Check("Voice (Kokoro)", True, config.voice.kokoro_voice)


def _check_vram(config: Config) -> Check:
    try:
        import torch

        if not torch.cuda.is_available():
            return Check("VRAM", True, "no CUDA (CPU inference)")
        free, _total = torch.cuda.mem_get_info()
        free_gb = free / 1e9
        need = 5.5 if config.backend.profile == "quality" else 4.0
        ok = free_gb >= need
        return Check(
            "VRAM",
            ok,
            f"{free_gb:.1f} GB free (need ~{need} GB for {config.backend.profile})",
        )
    except Exception:
        return Check("VRAM", True, "no CUDA (CPU inference)")


_CHECKS = (
    _check_postgres,
    _check_pgvector,
    _check_backend,
    _check_embeddings,
    _check_whisper,
    _check_voice,
    _check_vram,
)


def run_checks(config: Config) -> list[Check]:
    return [fn(config) for fn in _CHECKS]


def format_report(checks: list[Check]) -> str:
    width = max((len(c.name) for c in checks), default=0)
    lines = []
    for c in checks:
        tag = "OK  " if c.ok else "FAIL"
        lines.append(f"{tag}  {c.name.ljust(width)}  {c.detail}")
    return "\n".join(lines)
