from __future__ import annotations

from io_assistant.config import Config
from io_assistant.backend.interface import Backend
from io_assistant.backend.local import LocalBackend


def build_backend(config: Config) -> Backend:
    """IO only runs local models: the one backend is Ollama on this machine."""
    return LocalBackend(config)
