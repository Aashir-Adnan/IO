import os

import pytest

from tests.conftest import requires_db
from io_assistant.service.bootstrap import (
    BootstrapError, db_reachable, ensure_database)


@requires_db
def test_db_reachable_true(config):
    config.database_url = os.environ["IO_TEST_DATABASE_URL"]
    assert db_reachable(config) is True


@requires_db
def test_ensure_database_migrates_when_reachable(config, monkeypatch):
    config.database_url = os.environ["IO_TEST_DATABASE_URL"]
    calls = []
    monkeypatch.setattr(
        "io_assistant.service.bootstrap._alembic_upgrade",
        lambda cfg: calls.append("migrate"))
    ensure_database(config, start_container=False)
    assert calls == ["migrate"]


def test_ensure_database_no_docker_raises(config, monkeypatch):
    config.database_url = "postgresql+psycopg://io:io@127.0.0.1:59998/none"
    monkeypatch.setattr(
        "io_assistant.service.bootstrap.db_reachable", lambda *a, **k: False)
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(BootstrapError) as e:
        ensure_database(config)
    assert "docker" in str(e.value).lower()


# ── dependencies started alongside the database (concurrent boot) ──────────

def _no_subprocess(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("must not start anything")
    monkeypatch.setattr("subprocess.run", boom)
    monkeypatch.setattr("subprocess.Popen", boom)


def test_searxng_not_started_when_web_disabled(config, monkeypatch):
    from io_assistant.service.bootstrap import ensure_searxng
    config.web.enabled = False
    _no_subprocess(monkeypatch)
    ensure_searxng(config)          # no-op, no socket, no container


def test_ollama_not_touched_for_cloud_only_backend(config, monkeypatch):
    from io_assistant.service.bootstrap import ensure_ollama
    config.backend.provider = "anthropic"
    config.backend.embedder = "builtin"
    _no_subprocess(monkeypatch)
    monkeypatch.setattr("io_assistant.service.bootstrap.ollama_reachable",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no ping")))
    ensure_ollama(config)


def test_ollama_left_alone_when_already_up(config, monkeypatch):
    from io_assistant.service.bootstrap import ensure_ollama
    config.backend.provider = "local"
    _no_subprocess(monkeypatch)
    monkeypatch.setattr("io_assistant.service.bootstrap.ollama_reachable",
                        lambda *a, **k: True)
    ensure_ollama(config)


def test_ollama_spawned_with_the_resource_budget(config, monkeypatch):
    from io_assistant.service import bootstrap
    config.backend.provider = "local"
    up = iter([False, True])
    monkeypatch.setattr(bootstrap, "ollama_reachable", lambda *a, **k: next(up))
    monkeypatch.setattr(bootstrap, "_ollama_is_system_service", lambda: False)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/ollama")
    spawned = {}

    class FakePopen:
        def __init__(self, args, **kw):
            spawned["args"], spawned["env"] = args, kw.get("env", {})

    monkeypatch.setattr("subprocess.Popen", FakePopen)
    bootstrap.ensure_ollama(config, wait_s=1)
    assert spawned["args"][-1] == "serve"
    assert spawned["env"]["OLLAMA_MAX_LOADED_MODELS"] == "1"
    assert spawned["env"]["OLLAMA_NUM_PARALLEL"] == "1"


def test_models_ready_warms_the_local_model(config, monkeypatch):
    from io_assistant.service import bootstrap
    config.backend.provider = "local"
    monkeypatch.setattr(bootstrap, "ensure_ollama", lambda cfg, **k: None)
    warmed = []
    monkeypatch.setattr("io_assistant.backend.local.LocalBackend.warm",
                        lambda self: warmed.append(self._model))
    bootstrap.ensure_models(config)
    assert warmed == [config.backend.instruct_model]


def test_models_ready_explains_a_missing_model(config, monkeypatch):
    from io_assistant.backend.local import LocalBackendError
    from io_assistant.service import bootstrap
    config.backend.provider = "local"
    monkeypatch.setattr(bootstrap, "ensure_ollama", lambda cfg, **k: None)

    def missing(self):
        raise LocalBackendError("404 model not found")
    monkeypatch.setattr("io_assistant.backend.local.LocalBackend.warm", missing)
    with pytest.raises(bootstrap.BootstrapError, match="ollama pull"):
        bootstrap.ensure_models(config)


def test_models_ready_skips_cloud_only(config, monkeypatch):
    from io_assistant.service import bootstrap
    config.backend.provider = "anthropic"
    config.backend.embedder = "builtin"
    monkeypatch.setattr(bootstrap, "ensure_ollama",
                        lambda cfg, **k: (_ for _ in ()).throw(AssertionError("no ollama")))
    bootstrap.ensure_models(config)
