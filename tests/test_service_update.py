from pathlib import Path

from fastapi.testclient import TestClient

from io_assistant.service.app import create_app
from io_assistant.updates.check import UpdateStatus


class FakeUpdater:
    def __init__(self, status, repo=Path("/repo")):
        self.status = status
        self.repo = repo
        self.checks = 0

    def check_now(self):
        self.checks += 1
        return self.status


def _client(config, status, repo=Path("/repo")):
    app = create_app(config, orchestrator=object(), engine=object(),
                     conversations=object(), voice=object())
    app.state.updater = FakeUpdater(status, repo)
    spawned, exited = [], []
    app.state.spawn_update = lambda repo, relaunch: spawned.append((repo, relaunch))
    app.state.exit_fn = lambda: exited.append(1)
    return TestClient(app), app, spawned, exited


def test_get_update_disabled(config):
    config.updates.enabled = False
    c, *_ = _client(config, UpdateStatus())
    with c:
        assert c.get("/update").json() == {"enabled": False, "available": False}


def test_get_update_returns_cached_status_and_refresh_rechecks(config):
    st = UpdateStatus(available=True, behind=3, subjects=["a"], branch="main", sha="abc")
    c, app, *_ = _client(config, st)
    with c:
        body = c.get("/update").json()
        assert body["enabled"] and body["available"] and body["behind"] == 3
        assert app.state.updater.checks == 0
        c.get("/update?refresh=1")
        assert app.state.updater.checks == 1


def test_apply_refused_when_nothing_to_apply(config):
    c, _, spawned, exited = _client(config, UpdateStatus(available=False))
    with c:
        r = c.post("/update/apply")
    assert r.status_code == 409 and spawned == [] and exited == []


def test_apply_refused_when_tree_dirty(config):
    c, _, spawned, _ = _client(config, UpdateStatus(available=True, dirty=True))
    with c:
        r = c.post("/update/apply")
    assert r.status_code == 409 and "local changes" in r.json()["detail"]
    assert spawned == []


def test_apply_refused_without_a_repo(config):
    c, _, spawned, _ = _client(config, UpdateStatus(available=True), repo=None)
    with c:
        assert c.post("/update/apply").status_code == 409
    assert spawned == []


def test_apply_spawns_updater_then_exits(config):
    c, _, spawned, exited = _client(config, UpdateStatus(available=True, behind=1))
    with c:
        r = c.post("/update/apply")
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert spawned == [(Path("/repo"), "dev")] and exited == [1]


def test_apply_release_install_downloads_then_exits(config):
    st = UpdateStatus(kind="release", available=True, version="0.1.0", latest="0.2.0",
                      asset={"name": "IO.run", "url": "u", "sha256": "x"})
    c, app, spawned, exited = _client(config, st)
    applied = []
    app.state.apply_release = lambda u: applied.append(u)
    with c:
        body = c.get("/update").json()
        assert body["kind"] == "release" and body["latest"] == "0.2.0"
        r = c.post("/update/apply")
    assert r.status_code == 200 and applied == [app.state.updater]
    assert spawned == [] and exited == [1]


def test_apply_release_failure_keeps_io_running(config):
    from io_assistant.updates.release import ReleaseError

    st = UpdateStatus(kind="release", available=True, latest="0.2.0", asset={"name": "x"})
    c, app, _, exited = _client(config, st)

    def boom(u):
        raise ReleaseError("checksum mismatch for IO.run")

    app.state.apply_release = boom
    with c:
        r = c.post("/update/apply")
    assert r.status_code == 502 and "checksum" in r.json()["detail"]
    assert exited == []


def test_update_notice_is_shown_once(config, tmp_path):
    from io_assistant.updates.auto import NOTICE
    (tmp_path / NOTICE).parent.mkdir()
    (tmp_path / NOTICE).write_text('{"kind": "updated", "sha": "abc1234", "subjects": ["x"]}')
    c, *_ = _client(config, UpdateStatus(), repo=tmp_path)
    with c:
        assert c.get("/update/notice").json()["sha"] == "abc1234"
        assert c.get("/update/notice").json() == {}
