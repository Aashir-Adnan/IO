"""Engine registry: `[voice].engine` picks how IO speaks. `shared` is a dict
owned by the service that keeps loaded models alive between speakers (a
preview with unsaved settings builds a fresh speaker over the same models)."""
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


def _piper(cfg: VoiceConfig, shared: dict):
    from io_assistant.speak.piper import PiperEngine

    return PiperEngine(cfg, shared.setdefault("piper", {}))


def _kokoro(cfg: VoiceConfig, shared: dict):
    from io_assistant.speak.kokoro import KokoroEngine

    return KokoroEngine(cfg, shared.setdefault("kokoro", {}))


register("piper", _piper)
register("kokoro", _kokoro)


def build_speaker(cfg: VoiceConfig, shared: dict) -> PipelineSpeaker:
    factory = _FACTORIES.get(cfg.engine)
    if factory is None:
        raise SpeakError(f"unknown voice engine {cfg.engine!r} (have: {', '.join(available())})")
    return PipelineSpeaker(factory(cfg, shared), cfg)
