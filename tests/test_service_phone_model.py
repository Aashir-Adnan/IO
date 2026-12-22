"""POST /phone/complete — the paired phone's model calls run on the desktop's
local model (the phone has none, and IO never calls a cloud AI)."""
from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from io_assistant.backend.local import LocalBackend, LocalBackendError
from io_assistant.service.app import create_app


class _Model:
    def __init__(self, out="ok", fail=False):
        self.out, self.fail, self.calls = out, fail, []

    def complete(self, system, user, *, json_mode):
        self.calls.append((system, user, json_mode))
        if self.fail:
            raise LocalBackendError("ollama chat failed: down")
        return self.out


def _client(config, model):
    app = create_app(config, orchestrator=SimpleNamespace(_backend=model), engine=object(),
                     conversations=object(), voice=object())
    return TestClient(app)


def test_runs_the_prompt_on_the_local_model(config):
    m = _Model('{"steps": []}')
    with _client(config, m) as c:
        r = c.post("/phone/complete", json={"system": "sys", "user": "hi", "json": True})
    assert r.status_code == 200 and r.json() == {"text": '{"steps": []}'}
    assert m.calls == [("sys", "hi", True)]


def test_plain_text_by_default(config):
    m = _Model("Noted.")
    with _client(config, m) as c:
        assert c.post("/phone/complete", json={"system": "s", "user": "u"}).json()["text"] == "Noted."
    assert m.calls[0][2] is False


def test_model_down_is_503(config):
    with _client(config, _Model(fail=True)) as c:
        assert c.post("/phone/complete", json={"system": "s", "user": "u"}).status_code == 503


def test_oversized_prompt_is_rejected(config):
    m = _Model()
    with _client(config, m) as c:
        r = c.post("/phone/complete", json={"system": "s", "user": "x" * 200_001})
    assert r.status_code == 422 and m.calls == []


def test_needs_the_phone_token_when_one_is_set(config):
    config.service.remote_token = "s3cret-token-value"
    m = _Model()
    with _client(config, m) as c:
        assert c.post("/phone/complete", json={"system": "s", "user": "u"}).status_code == 401
        ok = c.post("/phone/complete", json={"system": "s", "user": "u"},
                    headers={"Authorization": "Bearer s3cret-token-value"})
    assert ok.status_code == 200 and len(m.calls) == 1


def test_local_backend_complete_is_one_ollama_chat(config, monkeypatch):
    seen = {}

    def fake_post(self, body, timeout):
        seen.update(body)
        return {"message": {"role": "assistant", "content": "hello"}}

    monkeypatch.setattr(LocalBackend, "_post_chat", fake_post)
    assert LocalBackend(config).complete("sys", "hi", json_mode=True) == "hello"
    assert seen["messages"] == [{"role": "system", "content": "sys"},
                                {"role": "user", "content": "hi"}]
    assert seen["format"] == "json"
