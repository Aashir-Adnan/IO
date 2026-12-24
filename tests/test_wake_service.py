"""The wake listener's lifecycle: gating, holds, switch, mic problems, confirm
step, download, and that it opens no sockets. Fake microphone + fake confirm."""
import socket

import time
import numpy as np
import pytest

from io_assistant.config import Config
from io_assistant.wake import features as F
from io_assistant.wake.features import FRAME
from io_assistant.wake.service import WakeService
from io_assistant.wake.source import MicUnavailable

rng = np.random.default_rng(3)


class FakeMic:
    def __init__(self, fail: str | None = None):
        self.on_audio, self.fail, self.starts, self.stops = None, fail, 0, 0

    def start(self, on_audio):
        if self.fail:
            raise MicUnavailable(self.fail)
        self.on_audio, self.starts = on_audio, self.starts + 1

    def stop(self):
        self.on_audio, self.stops = None, self.stops + 1


class FakeVerifier:
    def __init__(self, ok=True, ready=True):
        self.ok, self._ready, self.heard = ok, ready, []

    def confirm(self, samples):
        self.heard.append(len(samples))
        return self.ok

    def ready(self):
        return self._ready

    def maybe_unload(self):
        pass


class Head:
    def __init__(self, v=0.9):
        self.v = v

    def score(self, w):
        return self.v


@pytest.fixture
def cfg(config: Config) -> Config:
    return config


def loud(n=FRAME):
    return (rng.standard_normal(n) * 4000).astype(np.int16)


def make(cfg, tmp_path, *, mic=None, verifier="ok", head=0.9):
    mic = mic or FakeMic()
    ver = FakeVerifier() if verifier == "ok" else verifier
    s = WakeService(cfg, prefs_path=tmp_path / "ui.json", source=mic, verifier=ver,
                    head=Head(head), threaded=False)
    events = []
    s.subscribe(events.append)
    return s, mic, ver, events


def speak(s, mic, frames=12):
    """A moment of quiet room, then speech (a constant loud hum would be learned as the floor)."""
    for _ in range(10):
        mic.on_audio(loud() // 800)
    for _ in range(frames):
        mic.on_audio(loud())


def test_on_by_default_and_listening_once_started(cfg, tmp_path):
    s, mic, _, _ = make(cfg, tmp_path)
    assert s.state()["state"] == "off"            # nothing runs before start()
    s.start()
    assert s.state()["state"] == "listening" and mic.starts == 1


def test_no_wake_no_event(cfg, tmp_path):
    s, mic, ver, ev = make(cfg, tmp_path, head=0.1)
    s.start()
    speak(s, mic, 40)
    assert [e for e in ev if e["type"] == "wake"] == [] and ver.heard == []


def test_trigger_then_confirm_emits_wake(cfg, tmp_path):
    s, mic, ver, ev = make(cfg, tmp_path)
    s.start()
    speak(s, mic, 12)
    assert [e["type"] for e in ev if e["type"] == "wake"] == ["wake"]
    assert len(ver.heard) == 1 and ver.heard[0] <= int(16000 * 2.4)


def test_a_trigger_the_confirm_step_rejects_is_not_a_wake(cfg, tmp_path):
    s, mic, ver, ev = make(cfg, tmp_path, verifier=FakeVerifier(ok=False))
    s.start()
    speak(s, mic, 12)
    assert not [e for e in ev if e["type"] == "wake"]
    assert s.stats == {"triggers": 1, "confirmed": 0}


def test_after_a_wake_it_stays_quiet_while_the_command_is_spoken(cfg, tmp_path):
    s, mic, ver, ev = make(cfg, tmp_path)
    s.start()
    speak(s, mic, 12)
    speak(s, mic, 30)
    assert len([e for e in ev if e["type"] == "wake"]) == 1


def test_holds_close_the_microphone_and_release_reopens_it(cfg, tmp_path):
    s, mic, _, _ = make(cfg, tmp_path)
    s.start()
    s.hold("page1", "tts")
    assert mic.stops == 1 and s.state()["state"] == "paused" and s.state()["holds"] == ["tts"]
    s.hold("page1", "mic")
    s.release("page1", "tts")
    assert s.state()["state"] == "paused"          # still held for the mic flow
    s.release("page1", "mic")
    assert s.state()["state"] == "listening" and mic.starts == 2


def test_nothing_is_heard_right_after_resuming(cfg, tmp_path):
    s, mic, ver, ev = make(cfg, tmp_path)
    s.start()
    for _ in range(10):
        mic.on_audio(loud() // 800)                # the quiet room it has learned
    s.hold("p", "tts")
    s.release("p", "tts")
    for _ in range(6):
        mic.on_audio(loud())                       # IO's own voice tail
    assert not [e for e in ev if e["type"] == "wake"]


def test_a_closed_page_releases_its_holds(cfg, tmp_path):
    s, mic, _, _ = make(cfg, tmp_path)
    s.start()
    s.hold("page1", "call")
    s.drop_owner("page1")
    assert s.state()["state"] == "listening"


def test_off_switch_closes_the_mic_and_persists(cfg, tmp_path):
    s, mic, _, _ = make(cfg, tmp_path)
    s.start()
    assert s.set_enabled(False)["state"] == "off" and mic.stops == 1
    s2, mic2, _, _ = make(cfg, tmp_path)           # a new launch reads the same prefs
    s2.start()
    assert s2.state()["state"] == "off" and mic2.starts == 0
    assert s2.set_enabled(True)["state"] == "listening"


def test_master_switch_in_config(cfg, tmp_path):
    cfg.wake.enabled = False
    s, mic, _, _ = make(cfg, tmp_path)
    s.start()
    assert s.state()["state"] == "off" and mic.starts == 0


def test_no_microphone_stays_off_quietly(cfg, tmp_path):
    s, mic, _, ev = make(cfg, tmp_path, mic=FakeMic(fail="no microphone available"))
    s.start()                                       # must not raise
    st = s.state()
    assert st["state"] == "unavailable" and "microphone" in st["reason"]


def test_stop_releases_the_microphone(cfg, tmp_path):
    s, mic, _, _ = make(cfg, tmp_path)
    s.start()
    s.stop()
    assert mic.stops == 1 and s.state()["state"] != "listening"


def test_needs_the_confirm_model_before_it_listens(cfg, tmp_path):
    s, mic, _, _ = make(cfg, tmp_path, verifier=FakeVerifier(ready=False))
    s.start()
    st = s.state()
    assert st["state"] == "needs_download" and mic.starts == 0


def test_intro_flag_is_remembered(cfg, tmp_path):
    s, *_ = make(cfg, tmp_path)
    assert s.state()["intro_seen"] is False
    s.mark_intro_seen()
    assert make(cfg, tmp_path)[0].state()["intro_seen"] is True


def test_no_sockets_while_listening(cfg, tmp_path, monkeypatch):
    opened = []
    real = socket.socket.connect
    monkeypatch.setattr(socket.socket, "connect", lambda self, addr: (opened.append(addr), real(self, addr))[1])
    s, mic, _, _ = make(cfg, tmp_path)
    s.start()
    speak(s, mic, 30)
    s.stop()
    assert opened == []


# ---- HTTP + socket API -----------------------------------------------------
def _app(cfg, tmp_path):
    from fastapi.testclient import TestClient
    from io_assistant.service.app import create_app
    from io_assistant.wake.service import WakeService

    app = create_app(cfg, orchestrator=object(), engine=object(),
                     conversations=object(), voice=object())
    app.state.ui_prefs_path = tmp_path / "ui.json"
    mic = FakeMic()
    app.state.wake = WakeService(cfg, prefs_path=tmp_path / "ui.json", source=mic,
                                 verifier=FakeVerifier(), head=Head(0.9), threaded=False)
    return TestClient(app), app.state.wake, mic


def test_a_test_app_never_opens_the_microphone(cfg, tmp_path):
    from fastapi.testclient import TestClient
    from io_assistant.service.app import create_app

    app = create_app(cfg, orchestrator=object(), engine=object(),
                     conversations=object(), voice=object())
    with TestClient(app):
        assert app.state.wake.state()["state"] != "listening"


def test_http_switch(cfg, tmp_path):
    c, svc, mic = _app(cfg, tmp_path)
    with c:
        svc.start()
        assert c.get("/wake").json()["state"] == "listening"
        assert c.put("/wake", json={"enabled": False}).json()["state"] == "off"
        assert c.put("/wake", json={"enabled": True}).json()["state"] == "listening"
        assert c.post("/wake/intro-seen").json()["intro_seen"] is True


def test_socket_pushes_state_and_holds_follow_the_socket(cfg, tmp_path):
    c, svc, mic = _app(cfg, tmp_path)
    with c:
        svc.start()
        with c.websocket_connect("/ws/wake") as ws:
            assert ws.receive_json()["state"] == "listening"
            ws.send_json({"type": "hold", "reason": "tts"})
            ev = ws.receive_json()
            assert ev["state"] == "paused" and ev["holds"] == ["tts"]
            speak_after = svc.state()["state"]
        assert speak_after == "paused"
        # socket closed: the server drops the hold on its own loop, so wait for it
        deadline = time.monotonic() + 3
        while svc.state()["state"] != "listening" and time.monotonic() < deadline:
            time.sleep(0.02)
        assert svc.state()["state"] == "listening"


def test_socket_gets_the_wake_event(cfg, tmp_path):
    c, svc, mic = _app(cfg, tmp_path)
    with c:
        svc.start()
        with c.websocket_connect("/ws/wake") as ws:
            ws.receive_json()
            speak(svc, mic, 12)
            seen = [ws.receive_json()["type"] for _ in range(1)]
        assert seen == ["wake"]


# ---- hand-over of what was said right after the wake phrase ----------------
def test_takeover_returns_audio_since_the_phrase_and_lets_go_of_the_mic(cfg, tmp_path):
    s, mic, _, ev = make(cfg, tmp_path)
    s.start()
    speak(s, mic, 12)                               # "Hey IO" is confirmed in here
    assert [e for e in ev if e["type"] == "wake"]
    for _ in range(10):                             # ...and the user keeps talking
        mic.on_audio(loud())
    pre = s.takeover()
    n = len(pre) // 2
    assert 10 * F.FRAME <= n <= 23 * F.FRAME        # everything since the hit (stub head hits on frame 1 of 22)
    assert mic.stops == 1
    s.reconcile()
    assert mic.starts == 1                          # not reopened while the page takes over
    assert s.takeover() == b""                      # one shot


def test_takeover_without_a_wake_is_empty_but_still_releases(cfg, tmp_path):
    s, mic, _, _ = make(cfg, tmp_path)
    s.start()
    assert s.takeover() == b"" and mic.stops == 1


def test_takeover_endpoint(cfg, tmp_path):
    c, svc, mic = _app(cfg, tmp_path)
    with c:
        svc.start()
        speak(svc, mic, 12)
        r = c.post("/wake/takeover")
        assert r.status_code == 200 and r.headers["x-sample-rate"] == "16000"
        assert len(r.content) > 0 and len(r.content) % 2 == 0
