from __future__ import annotations

import importlib.util
import threading
import time

from io_assistant.config import Config, VoiceConfig
from io_assistant.speak import engines, studio
from io_assistant.speak.kokoro_assets import KokoroAssets
from io_assistant.speak.studio import PREVIEW_MAX_CHARS, PRESETS, SAMPLE_TEXT, SPECS, VOICES

NEEDS_DOWNLOAD = "Voice needs a one-time download"

__all__ = ["VoiceModels", "VoiceUnavailable", "PreviewGate"]


class VoiceUnavailable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class VoiceModels:
    """Lazily builds and caches Whisper + Kokoro for the service. A text-only
    user never loads a model."""

    def __init__(self, config: Config):
        self._config = config
        self.names_bias = None           # callable -> "Names: ..." prompt; set by the app
        self._transcriber = None
        self._speaker = None
        self._streamer = None
        self._shared: dict = {}          # the loaded Kokoro model, shared by every speaker
        self._dl_lock = threading.Lock()
        self._dl: dict = {"state": "idle"}

    def transcriber(self):
        if self._transcriber is None:
            try:
                from io_assistant.transcribe.whisper import WhisperTranscriber

                self._transcriber = WhisperTranscriber(self._config, bias=lambda: self.names_bias() if self.names_bias else "")
            except Exception as e:  # noqa: BLE001
                raise VoiceUnavailable(f"speech-to-text unavailable: {e}") from e
        return self._transcriber

    def streamer(self):
        """The local real-time transcriber (voice.stt_provider == 'whisper-stream')."""
        if self._streamer is None:
            try:
                from io_assistant.transcribe.streaming import StreamingWhisper

                self._streamer = StreamingWhisper(self._config, bias=lambda: self.names_bias() if self.names_bias else "")
            except Exception as e:  # noqa: BLE001
                raise VoiceUnavailable(f"streaming speech-to-text unavailable: {e}") from e
        return self._streamer

    # -- speaking: Kokoro only --------------------------------------------------
    def tts_ready(self) -> bool:
        return KokoroAssets(self._config.voice.kokoro_dir).ready()

    def _build(self, cfg: VoiceConfig):
        if not KokoroAssets(cfg.kokoro_dir).ready():
            raise VoiceUnavailable(NEEDS_DOWNLOAD)
        return engines.build_speaker(cfg, self._shared)

    def speaker(self):
        """The speaker every reply uses: the saved settings. Raises
        VoiceUnavailable("Voice needs a one-time download") until Kokoro is
        downloaded; text replies never depend on it."""
        if self._speaker is None:
            try:
                self._speaker = self._build(self._config.voice)
            except VoiceUnavailable:
                raise
            except Exception as e:  # noqa: BLE001
                raise VoiceUnavailable(f"text-to-speech unavailable: {e}") from e
        return self._speaker

    def reset_speaker(self) -> None:
        """Saved settings changed: the next reply builds a fresh speaker (the
        loaded model stays)."""
        self._speaker = None

    def preview_speaker(self, overrides: dict):
        """A speaker for settings that are not saved (the studio's Play)."""
        cfg = self._config.voice.model_copy(update=overrides)
        try:
            return self._build(cfg)
        except VoiceUnavailable:
            raise
        except Exception as e:  # noqa: BLE001
            raise VoiceUnavailable(f"text-to-speech unavailable: {e}") from e

    # -- Kokoro first-use download (background thread, polled by the UI) ------
    def kokoro_status(self) -> dict:
        assets = KokoroAssets(self._config.voice.kokoro_dir)
        ready = assets.ready()
        with self._dl_lock:
            dl = dict(self._dl)
        if dl["state"] in ("idle", "done"):
            dl["state"] = "ready" if ready else "missing"
        return {**dl, "ready": ready, "size_mb": round(assets.total_bytes() / 1e6)}

    def start_kokoro_download(self) -> dict:
        assets = KokoroAssets(self._config.voice.kokoro_dir)
        with self._dl_lock:
            if self._dl["state"] == "downloading" or assets.ready():
                return self.kokoro_status() if assets.ready() else dict(self._dl)
            self._dl = {"state": "downloading", "done": 0, "total": assets.missing_bytes(),
                        "file": "", "error": None}

        def progress(done, total, name):
            with self._dl_lock:
                self._dl.update(done=done, total=total, file=name)

        def run():
            try:
                assets.download(progress)
                end = {"state": "done", "error": None}
            except Exception as e:  # noqa: BLE001
                end = {"state": "error", "error": str(e)}
            with self._dl_lock:
                self._dl.update(end)

        threading.Thread(target=run, name="kokoro-download", daemon=True).start()
        return self.kokoro_status()

    # -- the studio's view of the world ---------------------------------------
    def studio_state(self) -> dict:
        v = self._config.voice
        return {
            "settings": {s.key: getattr(v, s.key) for s in SPECS},
            "specs": studio.describe(),
            "voices": [{"id": x.id, "name": x.name, "blurb": x.blurb, "gender": x.gender,
                        "accent": x.accent} for x in VOICES],
            "presets": [{"name": n, "text": t} for n, t in PRESETS],
            "sample_text": SAMPLE_TEXT,
            "max_chars": PREVIEW_MAX_CHARS,
            "kokoro": self.kokoro_status(),
            "active": {"voice": v.kokoro_voice,
                       "name": next(x.name for x in VOICES if x.id == v.kokoro_voice)},
        }

    def health(self) -> dict:
        whisper = importlib.util.find_spec("faster_whisper") is not None
        tts = self.tts_ready()
        reason = None
        if not whisper:
            reason = "faster-whisper not installed"
        return {
            "whisper": whisper,
            "tts": tts,
            "voice": self._config.voice.kokoro_voice,
            "reason": reason,
            "tts_note": None if tts else NEEDS_DOWNLOAD,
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

    def acquire(self):
        """Take the slot (or raise Busy); returns the function that frees it."""
        now = self._clock()
        with self._lock:
            self._stamps = [t for t in self._stamps if now - t < 60]
            if len(self._stamps) >= self._n:
                raise PreviewGate.Busy("Too many previews in a minute; wait a moment.")
            if not self._running.acquire(blocking=False):
                raise PreviewGate.Busy("The last preview is still being made.")
            self._stamps.append(now)
        return self._running.release
