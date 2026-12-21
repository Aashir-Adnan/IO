"""The voice studio's API: state, preview with unsaved settings, save → used
for replies. A fake engine stands in for the models; the settings file is real."""
import base64
import tomllib

import numpy as np
import pytest
from fastapi.testclient import TestClient

from io_assistant.speak import audio, engines
from io_assistant.speak.studio import describe
from io_assistant.service.app import create_app
from io_assistant.service.voice import PreviewGate, VoiceModels
from tests.conftest import requires_db

pytestmark = requires_db


class FakeEngine:
    name = "fake"

    def __init__(self, cfg):
        self.cfg = cfg

    def render(self, sentence, *, speed):
        return np.full(int(24000 * 0.1 / speed), 0.5, dtype=np.float32), 24000


@pytest.fixture
def client(config, fake_backend, db, tmp_path, monkeypatch):
    import io_assistant.orchestrator as orch
    from io_assistant.conversation.store import ConversationStore
    from io_assistant.orchestrator import Orchestrator

    monkeypatch.setattr(orch, "Embedder", lambda cfg: type("E", (), {
        "embed_one": lambda self, t: [0.0] * 768,
        "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})())
    engines.register("fake", lambda cfg, shared: FakeEngine(cfg))
    config.voice.engine = "fake"
    config.voice.kokoro_dir = str(tmp_path / "kokoro")
    config.voice.voices_dir = str(tmp_path / "piper")
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    app = create_app(config, orchestrator=o, engine=db.get_bind(),
                     conversations=ConversationStore(lambda: db), voice=VoiceModels(config))
    app.state.settings_path = tmp_path / "config.local.toml"
    return TestClient(app), app, tmp_path


def _dur(resp):
    x, r = audio.from_wav(base64.b64decode(resp.json()["audio_b64"]))
    return len(x) / r


def test_state_lists_specs_voices_and_kokoro_status(client):
    c, *_ = client
    s = c.get("/voice/studio").json()
    assert {r["key"] for r in s["specs"]} == {r["key"] for r in describe()}
    assert s["settings"]["engine"] == "fake" and s["settings"]["speed"] == 1.0
    assert s["kokoro"]["state"] == "missing" and s["kokoro"]["size_mb"]["fp16"] > 100
    assert any(v["id"] == "af_heart" for v in s["kokoro_voices"])
    assert all("installed" in v for v in s["piper_voices"])


def test_preview_uses_unsaved_settings_and_does_not_save(client):
    c, app, tmp = client
    fast = _dur(c.post("/voice/studio/preview", json={"text": "Hello there.", "settings": {"speed": 1.6}}))
    slow = _dur(c.post("/voice/studio/preview", json={"text": "Hello there.", "settings": {"speed": 0.6}}))
    assert slow > fast
    assert not (tmp / "config.local.toml").exists()
    assert app.state.voice._config.voice.speed == 1.0


def test_preview_rejects_bad_settings_and_text(client):
    c, *_ = client
    assert c.post("/voice/studio/preview", json={"text": "hi", "settings": {"speed": 99}}).status_code == 400
    assert c.post("/voice/studio/preview", json={"text": "hi", "settings": {"bogus": 1}}).status_code == 400
    assert c.post("/voice/studio/preview", json={"text": "  ", "settings": {}}).status_code == 400
    assert c.post("/voice/studio/preview", json={"text": "x" * 1500, "settings": {}}).status_code == 400


def test_preview_with_kokoro_not_downloaded_says_so(client):
    c, *_ = client
    r = c.post("/voice/studio/preview", json={"text": "hi", "settings": {"engine": "kokoro"}})
    assert r.status_code == 409 and "download" in r.json()["detail"].lower()


def test_save_writes_local_toml_and_live_config_and_replies_use_it(client):
    c, app, tmp = client
    r = c.put("/voice/studio", json={"settings": {"speed": 0.7, "pitch": 1.5, "gap_sentence": 0.5}})
    assert r.status_code == 200
    data = tomllib.loads((tmp / "config.local.toml").read_text())
    assert data["voice"]["speed"] == 0.7 and data["voice"]["pitch"] == 1.5
    v = app.state.voice._config.voice
    assert v.speed == 0.7 and v.gap_sentence == 0.5
    spoken = app.state.voice.speaker().synthesize("Hello there.")   # the reply path
    x, rate = audio.from_wav(spoken)
    assert rate == round(24000 * 2 ** (1.5 / 12))


def test_save_rejects_invalid_and_writes_nothing(client):
    c, app, tmp = client
    assert c.put("/voice/studio", json={"settings": {"speed": 7}}).status_code == 400
    assert not (tmp / "config.local.toml").exists()
    assert app.state.voice._config.voice.speed == 1.0


def test_save_keeps_other_local_overrides(client):
    c, app, tmp = client
    (tmp / "config.local.toml").write_text('[ui]\nname = "Sam"\n')
    c.put("/voice/studio", json={"settings": {"speed": 1.2}})
    data = tomllib.loads((tmp / "config.local.toml").read_text())
    assert data["ui"]["name"] == "Sam" and data["voice"]["speed"] == 1.2


def test_kokoro_download_endpoint_validates_model(client):
    c, *_ = client
    assert c.post("/voice/studio/kokoro/download", json={"model": "fp64"}).status_code == 400


def test_preview_gate_limits_rate_and_concurrency():
    t = [0.0]
    g = PreviewGate(per_minute=3, clock=lambda: t[0])
    for _ in range(3):
        with g.slot():
            pass
    with pytest.raises(PreviewGate.Busy):
        with g.slot():
            pass
    t[0] = 61.0
    with g.slot():
        with pytest.raises(PreviewGate.Busy):        # one at a time
            with g.slot():
                pass
