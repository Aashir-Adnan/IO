"""The suite must never start, stop or restart the user's containers, and must
only ever touch a test database (the app may be running against `io`)."""
import os
import subprocess

import pytest

from tests.conftest import ContainerGuardError, assert_test_database_url

pytestmark = pytest.mark.skipif(os.environ.get("IO_DOCKER_TESTS") == "1",
                                reason="guard is off under IO_DOCKER_TESTS=1")


@pytest.mark.parametrize("cmd", [
    ["docker", "compose", "-p", "io", "up", "-d", "db"],
    ["/usr/bin/docker", "restart", "io-db-1"],
    ["docker-compose", "stop"],
    ["podman", "stop", "io-db-1"],
    ["./dev.sh", "down"],
    ["bash", "/home/x/IO/dev.sh", "restart"],
    ["systemctl", "restart", "docker"],
    "docker compose stop -t 5 db searxng",
    "cd /x && ./dev.sh test",
])
def test_container_commands_are_refused(cmd):
    with pytest.raises(ContainerGuardError):
        subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True)


def test_os_system_docker_is_refused():
    with pytest.raises(ContainerGuardError):
        os.system("docker restart io-db-1")


def test_ordinary_subprocesses_still_run():
    r = subprocess.run(["git", "--version"], capture_output=True, text=True)
    assert r.returncode == 0
    # a path that merely mentions docker-compose.yml is not a docker call
    r = subprocess.run(["echo", "docker-compose.yml"], capture_output=True, text=True)
    assert r.stdout.strip() == "docker-compose.yml"


@pytest.mark.parametrize("url", [
    "postgresql+psycopg://io:io@localhost:5432/io",
    "postgresql+psycopg://io:io@localhost:5432/postgres",
    "postgresql+psycopg://io:io@localhost:5432/iotest_backup_prod",
])
def test_non_test_database_is_refused(url):
    with pytest.raises(pytest.UsageError):
        assert_test_database_url(url)


@pytest.mark.parametrize("url", [
    "postgresql+psycopg://io:io@localhost:5432/io_test",
    "postgresql+psycopg://io:io@localhost:5432/io_test_import?sslmode=disable",
    "postgresql://io:io@localhost/test_io",
])
def test_test_database_is_accepted(url):
    assert_test_database_url(url)


def test_bootstrap_never_recreates_running_containers(config, monkeypatch):
    """`compose up` from another checkout (a worktree, a scratch clone) sees a
    different bind-mount path and would recreate io-db-1 / io-searxng-1 under
    the running app. --no-recreate starts a stopped container as it is."""
    from io_assistant.service import bootstrap
    calls = []
    monkeypatch.setattr(bootstrap.subprocess, "run",
                        lambda args, **k: calls.append(args))
    monkeypatch.setattr(bootstrap.shutil, "which", lambda n: "/usr/bin/docker")
    up = iter([False, True])
    monkeypatch.setattr(bootstrap, "db_reachable", lambda *a, **k: next(up))
    monkeypatch.setattr(bootstrap, "_alembic_upgrade", lambda cfg: None)
    bootstrap.ensure_database(config)
    config.web.enabled, config.web.provider = True, "searxng"
    bootstrap.ensure_searxng(config)
    assert len(calls) == 2
    assert all("--no-recreate" in c for c in calls)


def test_config_fixture_targets_the_chosen_test_database(config):
    """Code under test that opens its own engine from `config` (the CLI, the
    service) must use the same database the suite was pointed at, so two
    worktrees on io_test_a / io_test_b never meet."""
    url = os.environ.get("IO_TEST_DATABASE_URL")
    if url:
        assert config.database_url == url
