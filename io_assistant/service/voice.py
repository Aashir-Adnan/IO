from __future__ import annotations

import contextlib
import importlib.util
import threading
import time
from pathlib import Path

from io_assistant.config import Config, VoiceConfig
from io_assistant.speak import engines
from io_assistant.speak.interface import SpeakError
from io_assistant.speak.kokoro_assets import MODEL_FILES, KokoroAssets
from io_assistant.speak.studio import KOKORO_VOICES, PIPER_CATALOG, SPECS, kokoro_voice_label

__all__ = ["VoiceModels", "VoiceUnavailable", "PreviewGate"]


class VoiceUnavailable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class VoiceModels:
    """Lazily builds and caches Whisper + Piper for the service. A text-only
    user never loads a model."""

    def __init__(self, config: Config):
        self._config = config
        self._transcriber = None
        self._speaker = None
        self._streamer = None
        self._shared: dict = {}          # loaded Piper/Kokoro models, shared by every speaker
        self._dl_lock = threading.Lock()
        self._dl: dict = {"state": "idle"}

    def transcriber(self):
        if self._transcriber is None:
            try:
                from io_assistant.transcribe.whisper import WhisperTranscriber

                self._transcriber = WhisperTranscriber(self._config)
            except Exception as e:  # noqa: BLE001
                raise VoiceUnavailable(f"speech-to-text unavailable: {e}") from e
        return self._transcriber

    def streamer(self):
        """The local real-time transcriber (voice.stt_provider == 'whisper-stream')."""
        if self._streamer is None:
            try:
                from io_assistant.transcribe.streaming import StreamingWhisper

                self._streamer = StreamingWhisper(self._config)
            except Exception as e:  # noqa: BLE001
                raise VoiceUnavailable(f"streaming speech-to-text unavailable: {e}") from e
        return self._streamer

    def _ensure_voice_model(self, cfg: VoiceConfig | None = None) -> None:
        """Download the configured Piper voice on first use if it's missing."""
        cfg = cfg or self._config.voice
        path = Path(cfg.voices_dir).expanduser() / f"{cfg.tts_voice}.onnx"
        if path.exists():
            return
        from piper.download_voices import download_voice

        path.parent.mkdir(parents=True, exist_ok=True)
        download_voice(cfg.tts_voice, path.parent)

    def _build(self, cfg: VoiceConfig):
        if cfg.engine == "piper":
            self._ensure_voice_model(cfg)
        sp = engines.build_speaker(cfg, self._shared)
        prepare = getattr(sp.engine, "prepare", None)
        if prepare:
            prepare()                    # fail now, not mid-reply
        return sp

    def speaker(self):
        """The speaker every reply uses: the saved settings. If Kokoro is chosen
        but not downloaded yet, the download starts and this reply uses Piper."""
        if self._speaker is None:
            try:
                cfg = self._config.voice
                if cfg.engine == "kokoro" and not KokoroAssets(cfg.kokoro_dir).ready(cfg.kokoro_model):
                    self.start_kokoro_download(cfg.kokoro_model)
                    return self._build(cfg.model_copy(update={"engine": "piper"}))
                self._speaker = self._build(cfg)
            except Exception as e:  # noqa: BLE001
                raise VoiceUnavailable(f"text-to-speech unavailable: {e}") from e
        return self._speaker

    def reset_speaker(self) -> None:
        """Saved settings changed: the next reply builds a fresh speaker (the
        loaded models stay)."""
        self._speaker = None

    def preview_speaker(self, overrides: dict):
        """A speaker for settings that are not saved (the studio's Play)."""
        cfg = self._config.voice.model_copy(update=overrides)
        try:
            return self._build(cfg)
        except SpeakError as e:
            raise VoiceUnavailable(str(e)) from e
        except Exception as e:  # noqa: BLE001
            raise VoiceUnavailable(f"text-to-speech unavailable: {e}") from e

    # -- Kokoro first-use download (background thread, polled by the UI) ------
    def kokoro_status(self) -> dict:
        cfg = self._config.voice
        assets = KokoroAssets(cfg.kokoro_dir)
        ready = {m: assets.ready(m) for m in MODEL_FILES}
        with self._dl_lock:
            dl = dict(self._dl)
        if dl["state"] == "idle":
            dl["state"] = "ready" if ready.get(cfg.kokoro_model) else "missing"
        elif dl["state"] == "done":
            dl["state"] = "ready"
        return {**dl, "ready": ready,
                "size_mb": {m: round(assets.total_bytes(m) / 1e6) for m in MODEL_FILES}}

    def start_kokoro_download(self, model: str) -> dict:
        assets = KokoroAssets(self._config.voice.kokoro_dir)
        with self._dl_lock:
            if self._dl["state"] == "downloading" or assets.ready(model):
                return dict(self._dl)
            self._dl = {"state": "downloading", "done": 0, "total": assets.missing_bytes(model),
                        "file": "", "error": None, "model": model}

        def progress(done, total, name):
            with self._dl_lock:
                self._dl.update(done=done, total=total, file=name)

        def run():
            try:
                assets.download(model, progress)
                end = {"state": "done", "error": None}
            except Exception as e:  # noqa: BLE001
                end = {"state": "error", "error": str(e)}
            with self._dl_lock:
                self._dl.update(end)

        threading.Thread(target=run, name="kokoro-download", daemon=True).start()
        return self.kokoro_status()

    # -- the studio's view of the world ---------------------------------------
    def piper_voices(self) -> list[dict]:
        d = Path(self._config.voice.voices_dir).expanduser()
        have = {p.stem for p in d.glob("*.onnx")} if d.exists() else set()
        names = list(dict.fromkeys([*sorted(have), *PIPER_CATALOG]))
        return [{"id": n, "installed": n in have} for n in names]

    def studio_state(self) -> dict:
        from io_assistant.speak import studio

        v = self._config.voice
        return {
            "settings": {s.key: getattr(v, s.key) for s in SPECS},
            "specs": studio.describe(),
            "piper_voices": self.piper_voices(),
            "kokoro_voices": [{"id": x, "label": kokoro_voice_label(x)} for x in KOKORO_VOICES],
            "kokoro": self.kokoro_status(),
            "active": {"engine": v.engine,
                       "voice": v.kokoro_voice if v.engine == "kokoro" else v.tts_voice},
        }

    def health(self) -> dict:
        whisper = importlib.util.find_spec("faster_whisper") is not None
        voice_path = self._config.voice.resolved_voice_path
        piper = (
            importlib.util.find_spec("piper") is not None
        ) and voice_path.exists()
        reason = None
        if not whisper:
            reason = "faster-whisper not installed"
        elif not piper:
            reason = f"Piper voice model missing: {voice_path}"
        return {
            "whisper": whisper,
            "piper": piper,
            "voice": self._config.voice.tts_voice,
            "engine": self._config.voice.engine,
            "reason": reason,
        }


class PreviewGate:
    """Studio previews: at most `per_minute` of them, one at a time."""

    class Busy(Exception):
        pass

    def __init__(self, per_minute: int = 20, clock=time.monotonic):
        self._n, self._clock = per_minute, clock
        self._stamps: list[float] = []
        self._lock = threading.Lock()
        self._running = threading.Lock()

    @contextlib.contextmanager
    def slot(self):
        now = self._clock()
        with self._lock:
            self._stamps = [t for t in self._stamps if now - t < 60]
            if len(self._stamps) >= self._n:
                raise PreviewGate.Busy("Too many previews in a minute; wait a moment.")
            if not self._running.acquire(blocking=False):
                raise PreviewGate.Busy("The last preview is still being made.")
            self._stamps.append(now)
        try:
            yield
        finally:
            self._running.release()
