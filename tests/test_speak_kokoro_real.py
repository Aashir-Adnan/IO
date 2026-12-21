"""Real Kokoro model (opt-in: IO_VOICE_TESTS=1). Downloads ~180 MB the first
time unless IO_KOKORO_DIR points at an existing download."""
import os

import numpy as np
import pytest

from io_assistant.config import VoiceConfig
from io_assistant.speak import audio, engines
from io_assistant.speak.kokoro_assets import KokoroAssets

pytestmark = [pytest.mark.voice,
              pytest.mark.skipif(os.environ.get("IO_VOICE_TESTS") != "1", reason="opt-in")]


def test_kokoro_real_synthesis_and_blend(tmp_path):
    kdir = os.environ.get("IO_KOKORO_DIR") or str(tmp_path / "kokoro")
    assets = KokoroAssets(kdir)
    if not assets.ready("fp16"):
        assets.download("fp16", lambda *a: None)
    shared: dict = {}
    plain = engines.build_speaker(VoiceConfig(engine="kokoro", kokoro_dir=kdir), shared)
    blend = engines.build_speaker(VoiceConfig(engine="kokoro", kokoro_dir=kdir, kokoro_voice_b="bm_george",
                                              kokoro_mix=0.5), shared)
    a, ra = audio.from_wav(plain.synthesize("Hello from IO. This is a test."))
    b, rb = audio.from_wav(blend.synthesize("Hello from IO. This is a test."))
    assert ra == rb == 24000 and len(a) > 24000 and np.max(np.abs(a)) > 0.05
    n = min(len(a), len(b))
    assert not np.allclose(a[:n], b[:n])         # the blend really changes the voice
