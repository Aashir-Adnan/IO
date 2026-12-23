"""Voice diagnostics: deterministic checks on the audio (no model), the
listen-back store (memory only, short-lived), per-step failures on the stream,
and the live noise-suppression switch."""
import io
import time
import tomllib
import wave

import numpy as np
from fastapi.testclient import TestClient

from io_assistant.service import app as app_mod
from io_assistant.service.app import create_app
from io_assistant.transcribe.diagnose import analyze
from io_assistant.transcribe.streaming import StreamSession
from tests.test_service_voice import FakeVoice

SR = 16_000


def tone(seconds=2.0, amp=0.3):
    t = np.arange(int(SR * seconds)) / SR
    return (amp * np.sin(2 * np.pi * 220 * t) * (np.sin(2 * np.pi * 3 * t) > 0)).astype("float32")


def pcm16(x) -> bytes:
    return (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()


# --- deterministic checks ----------------------------------------------------
def test_dead_mic_is_no_audio():
    r = analyze(np.zeros(SR * 2, dtype="float32"))
    assert r["verdict"] == "no_audio" and "No audio" in r["message"]


def test_whisper_quiet_is_too_quiet():
    rng = np.random.default_rng(0)
    r = analyze((rng.standard_normal(SR * 2) * 0.002).astype("float32"))
    assert r["verdict"] == "too_quiet"


def test_clipping_is_flagged():
    r = analyze(np.clip(tone(amp=3.0), -1, 1))
    assert r["verdict"] == "clipping" and r["clipped"] > 0.01


def test_normal_speech_like_audio_is_ok_with_a_speech_ratio():
    r = analyze(tone())
    assert r["verdict"] == "ok" and 0.3 < r["speech_ratio"] < 0.7 and r["seconds"] == 2.0


def test_empty_audio_is_no_audio():
    assert analyze(np.zeros(0, dtype="float32"))["verdict"] == "no_audio"


# --- the session keeps what it heard, in memory ------------------------------
class Eng:
    denoise = True

    def _run(self, a):
        return [(0.0, a.size / SR, "hi")]


def test_session_hands_back_raw_and_what_whisper_heard():
    rng = np.random.default_rng(1)
    x = tone(3.0) + (rng.standard_normal(SR * 3) * 0.03).astype("float32")
    s = StreamSession(Eng()); s.feed(pcm16(x))
    raw, heard = s.audio()
    assert raw.shape == heard.shape == x.shape
    assert np.sqrt((heard[:SR // 4] ** 2).mean()) < np.sqrt((raw[:SR // 4] ** 2).mean())   # suppressed
    e = Eng(); e.denoise = False
    s2 = StreamSession(e); s2.feed(pcm16(x))
    r2, h2 = s2.audio()
    assert np.allclose(r2, h2)


# --- the service ----------------------------------------------------------------
class AudioVoice(FakeVoice):
    """FakeVoice whose session also hands its audio back, like StreamSession."""
    def streamer(self):
        eng = super().streamer()
        outer = self

        class Eng2:
            def session(self_inner):
                s = eng.session()
                s._raw = bytearray()
                feed = s.feed
                s.feed = lambda b: (s._raw.extend(b), feed(b))[1]
                s.audio = lambda: (np.frombuffer(bytes(s._raw), "<i2").astype("float32") / 32768,
                                   np.frombuffer(bytes(s._raw), "<i2").astype("float32") / 32768 * 0.5)
                return s
        return Eng2()


def _app(config, voice=None):
    return create_app(config, orchestrator=object(), engine=object(), conversations=object(),
                      voice=voice or AudioVoice("move away on the tenth"))


def _say(c, pcm: bytes):
    with c.websocket_connect("/ws/transcribe") as ws:
        ws.send_bytes(pcm)
        time.sleep(0.6)                      # one pump tick: the level report
        ws.send_text('{"type":"end"}')
        seen = []
        for _ in range(40):
            m = ws.receive_json(); seen.append(m)
            if m["type"] == "final":
                return seen
    raise AssertionError(seen)


def wav_info(b: bytes):
    w = wave.open(io.BytesIO(b))
    return w.getframerate(), w.getnframes(), w.getnchannels()


def test_final_carries_deterministic_stats_and_the_stream_reports_its_level(config):
    with TestClient(_app(config)) as c:
        seen = _say(c, pcm16(tone(2.0)))
    final = seen[-1]
    assert final["stats"]["verdict"] == "ok" and final["stats"]["seconds"] == 2.0
    assert any(m["type"] == "level" and m["bytes"] > 0 for m in seen)


def test_dead_stream_is_reported_as_no_audio(config):
    with TestClient(_app(config)) as c:
        seen = _say(c, pcm16(np.zeros(SR)))
    assert seen[-1]["stats"]["verdict"] == "no_audio"


def test_listen_back_serves_raw_and_heard_wav_then_forgets(config, monkeypatch):
    with TestClient(_app(config)) as c:
        assert c.get("/voice/last/heard").status_code == 404
        _say(c, pcm16(tone(1.0)))
        raw, heard = c.get("/voice/last/raw"), c.get("/voice/last/heard")
        assert raw.status_code == heard.status_code == 200
        assert raw.headers["content-type"] == "audio/wav" and "no-store" in raw.headers["cache-control"]
        assert wav_info(raw.content) == (SR, SR, 1)
        assert not np.allclose(np.frombuffer(raw.content[44:], "<i2"), np.frombuffer(heard.content[44:], "<i2"))
        # a new utterance replaces it; time forgets it
        _say(c, pcm16(tone(0.5)))
        assert wav_info(c.get("/voice/last/raw").content)[1] == SR // 2
        monkeypatch.setattr(app_mod, "LAST_AUDIO_TTL_S", -1)
        assert c.get("/voice/last/raw").status_code == 404


def test_listen_back_never_touches_the_disk(config, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with TestClient(_app(config)) as c:
        _say(c, pcm16(tone(1.0)))
    assert list(tmp_path.iterdir()) == []


def test_a_failing_final_pass_says_why(config):
    class Boom(AudioVoice):
        def streamer(self):
            eng = super().streamer()

            class E:
                def session(self_):
                    s = eng.session()
                    s.finish = lambda: (_ for _ in ()).throw(RuntimeError("model exploded"))
                    return s
            return E()

    with TestClient(_app(config, Boom())) as c, c.websocket_connect("/ws/transcribe") as ws:
        ws.send_bytes(pcm16(tone(1.0)))
        ws.send_text('{"type":"end"}')
        got = []
        for _ in range(10):
            got.append(ws.receive_json())
            if got[-1]["type"] == "final":
                break
    assert any(m["type"] == "error" and "model exploded" in m["message"] for m in got)
    assert got[-1]["type"] == "final" and got[-1]["failed"].startswith("transcription failed")


def test_mic_test_returns_checks_and_stores_for_playback(config):
    with TestClient(_app(config)) as c:
        buf = io.BytesIO()
        w = wave.open(buf, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(pcm16(tone(2.0))); w.close()
        r = c.post("/voice/mictest", content=buf.getvalue()).json()
        assert r["raw"]["verdict"] == "ok" and r["heard"]["verdict"] in ("ok", "too_quiet", "no_audio")
        assert c.get("/voice/last/heard").status_code == 200
        assert c.post("/voice/mictest", content=b"not a wav").status_code == 400


def test_noise_suppression_switch_applies_live_and_persists(config, tmp_path):
    config.voice.denoise = True
    app = _app(config)
    app.state.settings_path = tmp_path / "config.local.toml"
    with TestClient(app) as c:
        assert c.get("/voice/input").json() == {"denoise": True}
        assert c.put("/voice/input", json={"denoise": False}).json() == {"denoise": False}
        assert config.voice.denoise is False
        assert tomllib.loads((tmp_path / "config.local.toml").read_text())["voice"]["denoise"] is False
        assert c.get("/voice/stt").json()["denoise"] is False
        assert c.put("/voice/input", json={"denoise": "yes"}).status_code == 400


def test_warm_loads_the_model_on_demand_and_on_every_stream(config):
    calls = []

    class V(AudioVoice):
        def streamer(self):
            eng = super().streamer()
            eng.warm = lambda: calls.append(1)
            return eng

    with TestClient(_app(config, V())) as c:
        assert c.post("/voice/warm").json() == {"warming": True}
        _say(c, pcm16(tone(0.5)))
    import time
    time.sleep(0.2)
    assert len(calls) == 2
