"""The voice studio's API: state, streamed preview with unsaved settings, save →
used for replies, and the download gate. A fake engine stands in for the model;
the settings file is real."""
import base64
import json
import tomllib

import numpy as np
import pytest
from fastapi.testclient import TestClient

from io_assistant.service.app import create_app
from io_assistant.service.voice import PreviewGate, VoiceModels
from io_assistant.speak import audio, engines
from io_assistant.speak import kokoro_assets
from io_assistant.speak.studio import PRESETS, PREVIEW_MAX_CHARS, VOICE_IDS
from tests.conftest import requires_db

pytestmark = requires_db

RATE = 24000


class FakeEngine:
    name = "fake"

    def __init__(self, cfg):
        self.cfg = cfg

    def render(self, sentence, *, speed):
        n = int(RATE * 0.02 * max(1, len(sentence.split())) / speed)
        return np.full(n, 0.5, dtype=np.float32), RATE


def _make(config, fake_backend, db, tmp_path, monkeypatch, ready):
    import io_assistant.orchestrator as orch
    from io_assistant.conversation.store import ConversationStore
    from io_assistant.orchestrator import Orchestrator

    monkeypatch.setattr(orch, "Embedder", lambda cfg: type("E", (), {
        "embed_one": lambda self, t: [0.0] * 768,
        "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})())
    monkeypatch.setitem(engines._FACTORIES, "kokoro", lambda cfg, shared: FakeEngine(cfg))
    monkeypatch.setattr(kokoro_assets.KokoroAssets, "ready", lambda self: ready)
    config.voice.kokoro_dir = str(tmp_path / "kokoro")
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    app = create_app(config, orchestrator=o, engine=db.get_bind(),
                     conversations=ConversationStore(lambda: db), voice=VoiceModels(config))
    app.state.settings_path = tmp_path / "config.local.toml"
    return TestClient(app), app, tmp_path


@pytest.fixture
def client(config, fake_backend, db, tmp_path, monkeypatch):
    return _make(config, fake_backend, db, tmp_path, monkeypatch, True)


@pytest.fixture
def client_not_downloaded(config, fake_backend, db, tmp_path, monkeypatch):
    return _make(config, fake_backend, db, tmp_path, monkeypatch, False)


def _lines(resp):
    return [json.loads(x) for x in resp.text.splitlines() if x.strip()]


def _audio(resp):
    """All streamed chunks joined back into one waveform, plus the final summary."""
    ls = _lines(resp)
    assert ls[-1].get("done") is True, ls[-1]
    xs = [audio.from_wav(base64.b64decode(x["audio_b64"]))[0] for x in ls[:-1]]
    return np.concatenate(xs), ls


def test_state_lists_two_voices_presets_and_status(client):
    c, *_ = client
    s = c.get("/voice/studio").json()
    assert {r["key"] for r in s["specs"]} == {"kokoro_voice", "speed", "volume"}
    assert [v["id"] for v in s["voices"]] == list(VOICE_IDS) and len(s["voices"]) == 2
    assert s["settings"] == {"kokoro_voice": "af_heart", "speed": 1.0, "volume": 1.0}
    assert [p["name"] for p in s["presets"]] == [p[0] for p in PRESETS]
    assert len(s["sample_text"]) > 100
    assert s["kokoro"]["state"] == "ready" and 320 < s["kokoro"]["size_mb"] < 340
    assert s["max_chars"] == PREVIEW_MAX_CHARS
    assert "piper" not in json.dumps(s).lower() and "engine" not in s["settings"]


def test_preview_streams_every_sentence_with_unsaved_settings(client):
    c, app, tmp = client
    text = PRESETS[1][1]                                           # the long paragraph
    r = c.post("/voice/studio/preview", json={"text": text, "settings": {"speed": 1.5, "kokoro_voice": "bf_emma"}})
    assert r.status_code == 200
    fast, lines = _audio(r)
    assert len(lines) > 4                                          # several chunks, first one early
    slow, _ = _audio(c.post("/voice/studio/preview", json={"text": text, "settings": {"speed": 0.7}}))
    assert len(slow) > len(fast)
    words = len(text.split())
    assert len(slow) / RATE > words * 0.02 / 0.7 * 0.9            # all the words are in the audio
    assert not (tmp / "config.local.toml").exists()
    assert app.state.voice._config.voice.speed == 1.0


def test_every_preset_and_the_sample_reach_the_engine_whole(client, monkeypatch):
    c, *_ = client
    seen = []
    orig = FakeEngine.render
    monkeypatch.setattr(FakeEngine, "render", lambda self, s, *, speed: (seen.append(s), orig(self, s, speed=speed))[1])
    import re
    for name, text in [*PRESETS, ("sample", c.get("/voice/studio").json()["sample_text"])]:
        seen.clear()
        for v in VOICE_IDS:
            r = c.post("/voice/studio/preview", json={"text": text, "settings": {"kokoro_voice": v, "speed": 0.7}})
            assert r.status_code == 200 and _lines(r)[-1]["done"]
        from io_assistant.speak.speech_text import prep_for_speech
        per_voice = len(seen) // len(VOICE_IDS)
        words = lambda x: re.findall(r"[a-z0-9']+", x.lower())      # noqa: E731
        assert words(" ".join(seen[:per_voice])) == words(prep_for_speech(text)), name


def test_preview_rejects_bad_settings_empty_text_and_removed_keys(client):
    c, *_ = client
    for st in ({"speed": 99}, {"bogus": 1}, {"pitch": 1}, {"engine": "piper"}, {"kokoro_voice": "af_sky"}):
        assert c.post("/voice/studio/preview", json={"text": "hi there", "settings": st}).status_code == 400
    assert c.post("/voice/studio/preview", json={"text": "  ", "settings": {}}).status_code == 400


def test_over_the_cap_is_a_clear_error_never_a_silent_cut(client):
    c, *_ = client
    text = "word. " * 400                                            # 2400 chars
    r = c.post("/voice/studio/preview", json={"text": text, "settings": {}})
    assert r.status_code == 400
    d = r.json()["detail"]
    assert str(len(text)) in d and str(PREVIEW_MAX_CHARS) in d and "cut" in d
    ok = "w" * 0 + ("word. " * (PREVIEW_MAX_CHARS // 6))
    assert len(ok) <= PREVIEW_MAX_CHARS
    r = c.post("/voice/studio/preview", json={"text": ok, "settings": {}})
    assert r.status_code == 200
    x, _ = _audio(r)
    assert len(x) / RATE >= (PREVIEW_MAX_CHARS // 6) * 0.02 * 0.9


def test_not_downloaded_says_so_plainly_and_is_not_an_error_elsewhere(client_not_downloaded):
    c, app, _ = client_not_downloaded
    s = c.get("/voice/studio").json()
    assert s["kokoro"]["state"] == "missing"
    r = c.post("/voice/studio/preview", json={"text": "hi there", "settings": {}})
    assert r.status_code == 409 and r.json()["detail"].startswith("Voice needs a one-time download")
    r = c.post("/voice/speak", json={"text": "hi there"})
    assert r.status_code == 409
    h = c.get("/voice/health").json()
    assert h["tts"] is False


def test_save_writes_local_toml_and_live_config_and_replies_use_it(client):
    c, app, tmp = client
    r = c.put("/voice/studio", json={"settings": {"speed": 0.7, "volume": 0.5, "kokoro_voice": "bf_emma"}})
    assert r.status_code == 200 and r.json()["settings"]["kokoro_voice"] == "bf_emma"
    data = tomllib.loads((tmp / "config.local.toml").read_text())
    assert data["voice"] == {"speed": 0.7, "volume": 0.5, "kokoro_voice": "bf_emma"}
    v = app.state.voice._config.voice
    assert v.speed == 0.7 and v.kokoro_voice == "bf_emma"
    x, rate = audio.from_wav(app.state.voice.speaker().synthesize("Hello there, how are you today."))
    assert np.max(np.abs(x)) == pytest.approx(0.25, abs=0.01)        # the saved volume
    assert rate == RATE


def test_save_drops_obsolete_voice_keys_but_keeps_other_overrides(client):
    c, app, tmp = client
    (tmp / "config.local.toml").write_text(
        '[ui]\nname = "Sam"\n\n[voice]\nengine = "piper"\nnoise_scale = 0.9\npitch = 2.0\nspeak_in_app = true\nspeed = 1.2\n')
    assert c.put("/voice/studio", json={"settings": {"volume": 0.9}}).status_code == 200
    data = tomllib.loads((tmp / "config.local.toml").read_text())
    assert data["ui"]["name"] == "Sam"
    assert data["voice"] == {"speak_in_app": True, "speed": 1.2, "volume": 0.9}


def test_save_rejects_invalid_and_writes_nothing(client):
    c, app, tmp = client
    assert c.put("/voice/studio", json={"settings": {"speed": 7}}).status_code == 400
    assert c.put("/voice/studio", json={"settings": {"pitch": 1}}).status_code == 400
    assert not (tmp / "config.local.toml").exists()
    assert app.state.voice._config.voice.speed == 1.0


def test_voice_speak_streams_replies_of_any_length_with_saved_settings(client):
    c, app, _ = client
    c.put("/voice/studio", json={"settings": {"speed": 0.8}})
    text = ("This is a rather long answer with plenty of words in it, " * 6 + "and then it ends. ") * 14   # ~5k chars
    assert len(text) > PREVIEW_MAX_CHARS * 2
    r = c.post("/voice/speak", json={"text": text})
    assert r.status_code == 200
    x, lines = _audio(r)
    assert len(x) / RATE > len(text.split()) * 0.02 / 0.8 * 0.9
    assert lines[-1]["chunks"] == len(lines) - 1


def test_voice_speak_refuses_absurd_input_instead_of_cutting_it(client):
    c, *_ = client
    assert c.post("/voice/speak", json={"text": "a " * 40000}).status_code == 413
    assert c.post("/voice/speak", json={"text": ""}).status_code == 400


def test_download_endpoint_starts_it_without_a_model_choice(client_not_downloaded, monkeypatch):
    c, app, _ = client_not_downloaded
    ran = []
    monkeypatch.setattr(kokoro_assets.KokoroAssets, "download", lambda self, progress: ran.append(1) or progress(5, 5, "x"))
    r = c.post("/voice/studio/kokoro/download", json={})
    assert r.status_code == 200
    import time
    for _ in range(50):
        if ran:
            break
        time.sleep(0.05)
    assert ran == [1]


def test_preview_gate_limits_rate_and_concurrency():
    t = [0.0]
    g = PreviewGate(per_minute=3, clock=lambda: t[0])
    for _ in range(3):
        g.acquire()()
    with pytest.raises(PreviewGate.Busy):
        g.acquire()
    t[0] = 61.0
    release = g.acquire()
    with pytest.raises(PreviewGate.Busy):                 # one at a time
        g.acquire()
    release()
    g.acquire()()
