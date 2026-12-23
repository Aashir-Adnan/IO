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


@pytest.fixture
def fake_ollama():
    from tests.fake_ollama import FakeOllama
    made = []

    def make(installed):
        f = FakeOllama(installed=installed)
        made.append(f)
        return f
    yield make
    for f in made:
        f.stop()


def _local(config, fake):
    config.backend.provider = "local"
    config.backend.ollama_url = fake.url
    config.backend.embedder = "builtin"


def test_models_ready_warms_the_local_model(config, monkeypatch, fake_ollama):
    from io_assistant.service import bootstrap
    f = fake_ollama([(config.backend.instruct_model, "sha256:a")])
    _local(config, f)
    warmed = []
    monkeypatch.setattr("io_assistant.backend.local.LocalBackend.warm",
                        lambda self: warmed.append(self._model))
    bootstrap.ensure_models(config)
    assert warmed == [config.backend.instruct_model]


def test_missing_model_offers_a_download(config, monkeypatch, fake_ollama):
    from io_assistant.service import bootstrap
    f = fake_ollama([("something-else:1b", "sha256:z")])
    _local(config, f)
    config.backend.instruct_model = "qwen2.5:7b"
    monkeypatch.setattr("io_assistant.backend.local.LocalBackend.warm",
                        lambda self: (_ for _ in ()).throw(AssertionError("must not load")))
    with pytest.raises(bootstrap.BootstrapError) as e:
        bootstrap.ensure_models(config)
    err = e.value
    assert "ollama pull qwen2.5:7b" in err.message          # typed fallback stays
    pl = err.payload()
    assert pl["kind"] == "pull" and pl["retry"] is True
    assert [m["name"] for m in pl["models"]] == ["qwen2.5:7b"]
    assert pl["models"][0]["size"] == "4.7 GB"
    assert pl["command"] == "ollama pull qwen2.5:7b"
    assert "qwen2.5:7b" in pl["headline"] and "installed" in pl["headline"]


def test_an_installed_alias_counts_and_is_the_name_used(config, monkeypatch, fake_ollama):
    """qwen2.5:7b and qwen2.5:7b-instruct are the same weights (same digest in
    Ollama's library): the installed one is used, nothing is downloaded."""
    from io_assistant.service import bootstrap
    f = fake_ollama([("qwen2.5:7b-instruct", "sha256:845dbda0ea48")])
    _local(config, f)
    config.backend.instruct_model = "qwen2.5:7b"
    warmed = []
    monkeypatch.setattr("io_assistant.backend.local.LocalBackend.warm",
                        lambda self: warmed.append(self._model))
    bootstrap.ensure_models(config)
    assert config.backend.instruct_model == "qwen2.5:7b-instruct"
    assert warmed == ["qwen2.5:7b-instruct"]


def test_ollama_embedder_needs_its_model_too(config, monkeypatch, fake_ollama):
    from io_assistant.service import bootstrap
    f = fake_ollama([(config.backend.instruct_model, "sha256:a")])
    _local(config, f)
    config.backend.embedder = "ollama"
    config.backend.embed_model = "nomic-embed-text"
    with pytest.raises(bootstrap.BootstrapError) as e:
        bootstrap.ensure_models(config)
    pl = e.value.payload()
    assert pl["kind"] == "pull"
    assert [m["name"] for m in pl["models"]] == ["nomic-embed-text"]
    # ":latest" is the same model
    f.installed.append(("nomic-embed-text:latest", "sha256:n"))
    monkeypatch.setattr("io_assistant.backend.local.LocalBackend.warm", lambda self: None)
    bootstrap.ensure_models(config)


def test_builtin_embedder_needs_no_ollama_model(config, monkeypatch, fake_ollama):
    from io_assistant.service import bootstrap
    f = fake_ollama([(config.backend.instruct_model, "sha256:a")])
    _local(config, f)
    monkeypatch.setattr("io_assistant.backend.local.LocalBackend.warm", lambda self: None)
    bootstrap.ensure_models(config)


def test_both_missing_are_offered_together(config, fake_ollama):
    from io_assistant.service import bootstrap
    f = fake_ollama([])
    _local(config, f)
    config.backend.embedder = "ollama"
    with pytest.raises(bootstrap.BootstrapError) as e:
        bootstrap.ensure_models(config)
    names = [m["name"] for m in e.value.payload()["models"]]
    assert names == [config.backend.instruct_model, config.backend.embed_model]


def test_ollama_not_installed_points_at_the_installer(config, monkeypatch):
    from io_assistant.service import bootstrap
    config.backend.provider = "local"
    config.backend.ollama_url = "http://127.0.0.1:9"
    monkeypatch.setattr("shutil.which", lambda n: None)
    with pytest.raises(bootstrap.BootstrapError) as e:
        bootstrap.ensure_ollama(config)
    pl = e.value.payload()
    assert pl["kind"] == "install_ollama" and pl["link"]["key"] == "ollama" and pl["retry"]
    assert bootstrap.LINKS["ollama"].startswith("https://ollama.com")


def test_ollama_system_service_gets_the_command_and_retry(config, monkeypatch):
    from io_assistant.service import bootstrap
    config.backend.provider = "local"
    config.backend.ollama_url = "http://127.0.0.1:9"
    monkeypatch.setattr("shutil.which", lambda n: "/usr/bin/ollama")
    monkeypatch.setattr(bootstrap, "_ollama_is_system_service", lambda: True)
    with pytest.raises(bootstrap.BootstrapError) as e:
        bootstrap.ensure_ollama(config)
    pl = e.value.payload()
    assert pl["kind"] == "ollama_stopped" and pl["command"] == "sudo systemctl start ollama"
    assert pl["retry"]


def test_docker_missing_points_at_docker_with_retry(config, monkeypatch):
    config.database_url = "postgresql+psycopg://io:io@127.0.0.1:59998/none"
    monkeypatch.setattr("io_assistant.service.bootstrap.db_reachable", lambda *a, **k: False)
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(BootstrapError) as e:
        ensure_database(config)
    pl = e.value.payload()
    assert pl["kind"] == "docker" and pl["link"]["key"] == "docker" and pl["retry"]


def test_models_ready_skips_cloud_only(config, monkeypatch):
    from io_assistant.service import bootstrap
    config.backend.provider = "anthropic"
    config.backend.embedder = "builtin"
    monkeypatch.setattr(bootstrap, "ensure_ollama",
                        lambda cfg, **k: (_ for _ in ()).throw(AssertionError("no ollama")))
    bootstrap.ensure_models(config)
