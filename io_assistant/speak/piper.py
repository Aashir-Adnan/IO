from __future__ import annotations

import io
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np

from io_assistant.config import Config, VoiceConfig
from io_assistant.speak import audio
from io_assistant.speak.interface import SpeakError
from io_assistant.speak.pipeline import PipelineSpeaker

__all__ = ["PiperEngine", "PiperSpeaker"]


class PiperEngine:
    """One sentence → samples with a Piper voice (python package, or the
    `piper` binary as a fallback). Loaded voices are shared through `cache`."""

    name = "piper"

    def __init__(self, cfg: VoiceConfig, cache: dict | None = None):
        self._cfg = cfg
        self._path = Path(cfg.voices_dir).expanduser() / f"{cfg.tts_voice}.onnx"
        self._cache = cache if cache is not None else {}

    def prepare(self) -> None:
        if not self._path.exists():
            raise SpeakError(
                f"Piper voice not found: {self._path}\n"
                f"Download it, e.g.: python -m piper.download_voices "
                f"{self._cfg.tts_voice} --data-dir {self._path.parent}"
            )

    def _voice(self):
        key = str(self._path)
        if key not in self._cache:
            from piper import PiperVoice  # type: ignore

            self._cache[key] = PiperVoice.load(key)
        return self._cache[key]

    def render(self, sentence: str, *, speed: float) -> tuple[np.ndarray, int]:
        try:
            from piper import SynthesisConfig  # type: ignore
            have_pkg = True
        except ImportError:
            have_pkg = False

        if have_pkg:
            cfg = SynthesisConfig(
                length_scale=self._cfg.length_scale / speed,
                noise_scale=self._cfg.noise_scale,
                noise_w_scale=self._cfg.noise_w_scale,
            )
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                self._voice().synthesize_wav(sentence, wf, syn_config=cfg)
            return audio.from_wav(buf.getvalue())

        binary = self._cfg.piper_bin or shutil.which("piper")
        if not binary:
            raise SpeakError(
                "Piper not available: install `piper-tts` or put a `piper` "
                "binary on PATH (or set [voice].piper_bin)."
            )
        proc = subprocess.run(
            [binary, "--model", str(self._path), "--output_file", "-",
             "--length_scale", str(self._cfg.length_scale / speed)],
            input=sentence.encode(), capture_output=True,
        )
        if proc.returncode != 0:
            raise SpeakError(f"piper failed: {proc.stderr.decode()[:200]}")
        return audio.from_wav(proc.stdout)


class PiperSpeaker(PipelineSpeaker):
    def __init__(self, config: Config, cache: dict | None = None):
        super().__init__(PiperEngine(config.voice, cache), config.voice)

    def _check_voice(self) -> None:
        self.engine.prepare()
