"""Engine registry. IO speaks with Kokoro; the registry is the seam tests use to
swap in a fake engine so CI never loads a model. `shared` is a dict owned by the
service that keeps the loaded model alive between speakers (a preview with
unsaved settings builds a fresh speaker over the same model)."""
from __future__ import annotations

from typing import Callable

from io_assistant.config import VoiceConfig
from io_assistant.speak.interface import SpeakError
from io_assistant.speak.pipeline import PipelineSpeaker

__all__ = ["register", "build_speaker", "available"]

_FACTORIES: dict[str, Callable[[VoiceConfig, dict], object]] = {}


def register(name: str, factory: Callable[[VoiceConfig, dict], object]) -> None:
    _FACTORIES[name] = factory


def available() -> list[str]:
    return sorted(_FACTORIES)


def _kokoro(cfg: VoiceConfig, shared: dict):
    from io_assistant.speak.kokoro import KokoroEngine

    return KokoroEngine(cfg, shared.setdefault("kokoro", {}))


register("kokoro", _kokoro)


def build_speaker(cfg: VoiceConfig, shared: dict, engine: str = "kokoro") -> PipelineSpeaker:
    factory = _FACTORIES.get(engine)
    if factory is None:
        raise SpeakError(f"unknown voice engine {engine!r} (have: {', '.join(available())})")
    return PipelineSpeaker(factory(cfg, shared), cfg)
