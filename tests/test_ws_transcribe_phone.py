"""The phone streams its mic to the desktop's local Whisper over /ws/transcribe
(local-first case 11): bearer-gated like every route, capped, in memory only."""
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from io_assistant.service import app as app_mod
from io_assistant.service.app import create_app
from tests.test_service_voice import FakeVoice


def _app(config, voice=None):
    return create_app(config, orchestrator=object(), engine=object(),
                      conversations=object(), voice=voice or FakeVoice("move away on the tenth"))


def test_ws_transcribe_needs_the_bearer_token_when_one_is_set(config):
    config.service.remote_token = "s3cret"
    with TestClient(_app(config)) as c:
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws/transcribe") as ws:
                ws.receive_json()
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws/transcribe", headers={"Authorization": "Bearer nope"}) as ws:
                ws.receive_json()


def test_ws_transcribe_streams_with_the_token_whatever_the_stt_provider(config):
    config.service.remote_token = "s3cret"
    config.voice.stt_provider = "whisper"            # phone needs no desktop setting
    with TestClient(_app(config)) as c, c.websocket_connect(
            "/ws/transcribe", headers={"Authorization": "Bearer s3cret"}) as ws:
        ws.send_bytes(b"\x00\x01" * 8000)
        ws.send_text('{"type":"end"}')
        for _ in range(30):
            msg = ws.receive_json()
            if msg["type"] == "final":
                assert msg["text"] == "move away on the tenth"
                break
        else:
            raise AssertionError("no final")


def test_ws_transcribe_caps_the_audio_and_still_answers(config, monkeypatch):
    monkeypatch.setattr(app_mod, "MAX_STREAM_BYTES", 6_400)       # 0.2 s
    with TestClient(_app(config)) as c, c.websocket_connect("/ws/transcribe") as ws:
        ws.send_bytes(b"\x00\x01" * 4000)
        ws.send_bytes(b"\x00\x01" * 4000)                          # over the cap
        seen = []
        for _ in range(30):
            msg = ws.receive_json()
            seen.append(msg["type"])
            if msg["type"] == "final":
                assert msg.get("limit") is True
                break
        else:
            raise AssertionError(seen)


def test_ws_transcribe_cancel_discards_without_a_final(config):
    with TestClient(_app(config)) as c, c.websocket_connect("/ws/transcribe") as ws:
        ws.send_bytes(b"\x00\x01" * 8000)
        ws.send_text('{"type":"cancel"}')
        with pytest.raises(WebSocketDisconnect):
            for _ in range(10):
                assert ws.receive_json()["type"] != "final"


@pytest.mark.voice
@pytest.mark.skipif(__import__("os").environ.get("IO_VOICE_TESTS") != "1", reason="opt-in")
def test_real_speech_through_the_local_whisper_over_the_socket(config, tmp_path):
    """Kokoro says a sentence, it is resampled to 16 kHz PCM16 (what the phone
    sends), streamed in 100 ms frames to /ws/transcribe with the bearer token, and
    the real local Whisper (tiny.en) must hear it."""
    import os
    import re

    import numpy as np

    from io_assistant.config import VoiceConfig
    from io_assistant.service.voice import VoiceModels
    from io_assistant.speak import audio, engines

    from io_assistant.speak.kokoro_assets import KokoroAssets

    cfg = VoiceConfig(kokoro_dir=os.path.expanduser(
        os.environ.get("IO_KOKORO_DIR", "~/.local/share/io/kokoro")))
    if not KokoroAssets(cfg.kokoro_dir).ready():
        pytest.skip("Kokoro (fp32) not downloaded; set IO_KOKORO_DIR")
    x, rate = audio.from_wav(engines.build_speaker(cfg, {}).synthesize("Remind me to water the plants tomorrow morning."))
    n = int(len(x) * 16_000 / rate)
    pcm = (np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x) * 32767).astype("<i2").tobytes()
    config.voice.whisper_stream_model = "tiny.en"
    config.service.remote_token = "s3cret"
    voice = VoiceModels(config)
    app = create_app(config, orchestrator=object(), engine=object(), conversations=object(), voice=voice)
    with TestClient(app) as c, c.websocket_connect(
            "/ws/transcribe", headers={"Authorization": "Bearer s3cret"}) as ws:
        for i in range(0, len(pcm), 3200):
            ws.send_bytes(pcm[i:i + 3200])
        ws.send_text('{"type":"end"}')
        final = ""
        for _ in range(200):
            m = ws.receive_json()
            if m["type"] == "final":
                final = m["text"]
                break
    words = re.findall(r"[a-z']+", final.lower())
    assert {"water", "plants", "tomorrow"} <= set(words), final


@pytest.mark.voice
@pytest.mark.skipif(__import__("os").environ.get("IO_VOICE_TESTS") != "1", reason="opt-in")
def test_short_real_audio_runs_through_the_real_whisper_over_the_socket(config):
    """The 1 s 16 kHz fixture (a tone, not speech) in phone-sized frames through the
    real local faster-whisper (tiny.en): the socket, framing, partial polling and
    final all work end to end without error. Speech accuracy is the Kokoro test above."""
    import wave
    from pathlib import Path

    from io_assistant.service.voice import VoiceModels

    with wave.open(str(Path(__file__).parent / "fixtures" / "audio" / "hello.wav")) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)
        pcm = w.readframes(w.getnframes())
    config.voice.whisper_stream_model = "tiny.en"
    config.service.remote_token = "s3cret"
    app = create_app(config, orchestrator=object(), engine=object(), conversations=object(),
                     voice=VoiceModels(config))
    with TestClient(app) as c, c.websocket_connect(
            "/ws/transcribe", headers={"Authorization": "Bearer s3cret"}) as ws:
        for i in range(0, len(pcm), 3200):
            ws.send_bytes(pcm[i:i + 3200])
        ws.send_text('{"type":"end"}')
        for _ in range(100):
            m = ws.receive_json()
            assert m["type"] != "error", m
            if m["type"] == "final":
                assert isinstance(m["text"], str)
                break
        else:
            raise AssertionError("no final")
