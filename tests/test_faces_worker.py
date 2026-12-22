"""The background job against a real database and a fake engine. The worker's
own session factory commits, so these tests clean up after themselves."""
import pytest
from sqlalchemy import delete, func, select

from io_assistant.config import FacesConfig
from io_assistant.db import models as m
from io_assistant.db.base import make_session_factory
from io_assistant.faces import store
from io_assistant.faces.worker import FaceService
from io_assistant.importer.worker import TurnGate
from tests.conftest import requires_db
from tests.faces_helpers import FakeEngine, face, identity, sample

pytestmark = requires_db


class _Models:
    _assets: dict = {}
    def ready(self): return True
    def path(self, k): return None


@pytest.fixture
def svc_env(engine, tmp_path):
    sf = make_session_factory(engine)
    cfg = FacesConfig(crops_dir=str(tmp_path / "crops"), throttle=0.0, merge_every=3)
    with sf() as s:
        for t in (m.FaceExclusion, m.Face, m.FaceFile, m.FaceCluster, m.FaceFolder, m.FaceSettings, m.FileNode):
            s.execute(delete(t))
        s.commit()
    yield sf, cfg
    with sf() as s:
        for t in (m.FaceExclusion, m.Face, m.FaceFile, m.FaceCluster, m.FaceFolder, m.FaceSettings, m.FileNode):
            s.execute(delete(t))
        s.commit()


def _nodes(sf, paths, chash="h1"):
    with sf() as s:
        for p in paths:
            s.add(m.FileNode(path=p, path_key=p, parent_key=p.rsplit("/", 1)[0], kind="file",
                             media_kind="image", content_hash=chash, status="ok"))
        s.commit()


def _svc(sf, cfg, eng, gate=None):
    return FaceService(sf, cfg, gate=gate, models=_Models(), engine_factory=lambda: eng)


def _drain(svc, limit=50):
    n = 0
    while svc.step() and n < limit:
        n += 1
    return n


def test_nothing_runs_until_enabled_and_a_folder_is_opted_in(svc_env):
    sf, cfg = svc_env
    _nodes(sf, ["/pics/a.jpg"])
    eng = FakeEngine({"/pics/a.jpg": [face(sample(identity(1), 1))]})
    svc = _svc(sf, cfg, eng)
    assert svc.step() is False and eng.seen == []           # switch off
    svc.set_enabled(True)
    assert svc.step() is False and eng.seen == []           # no folder yet
    svc.add_folder("/pics")
    assert svc.step() is True and eng.seen == ["/pics/a.jpg"]


def test_only_opted_in_folders_are_analysed(svc_env):
    sf, cfg = svc_env
    _nodes(sf, ["/in/a.jpg", "/out/b.jpg", "/inside/c.jpg"])
    eng = FakeEngine()
    svc = _svc(sf, cfg, eng)
    svc.set_enabled(True)
    svc.add_folder("/in")
    _drain(svc)
    assert eng.seen == ["/in/a.jpg"]                         # "/inside" is not under "/in"


def test_incremental_by_hash_and_resumable(svc_env):
    sf, cfg = svc_env
    _nodes(sf, ["/p/a.jpg", "/p/b.jpg"])
    eng = FakeEngine()
    svc = _svc(sf, cfg, eng)
    svc.set_enabled(True); svc.add_folder("/p")
    _drain(svc)
    assert sorted(eng.seen) == ["/p/a.jpg", "/p/b.jpg"]
    svc2 = _svc(sf, cfg, eng)                                # "restart": nothing to redo
    _drain(svc2)
    assert len(eng.seen) == 2
    with sf() as s:                                          # photo changed on disk → re-analysed
        s.execute(m.FileNode.__table__.update().where(m.FileNode.path == "/p/a.jpg").values(content_hash="h2"))
        s.commit()
    svc2.wake()
    _drain(svc2)
    assert eng.seen.count("/p/a.jpg") == 2 and eng.seen.count("/p/b.jpg") == 1


def test_photos_without_faces_and_failures_are_not_retried(svc_env):
    sf, cfg = svc_env
    _nodes(sf, ["/p/none.jpg", "/p/bad.jpg"])

    class Boom(FakeEngine):
        def analyse(self, path):
            if "bad" in str(path):
                raise OSError("cannot identify image file")
            return super().analyse(path)
    eng = Boom()
    svc = _svc(sf, cfg, eng)
    svc.set_enabled(True); svc.add_folder("/p")
    _drain(svc)
    with sf() as s:
        rows = {r.file_id: r for r in s.execute(select(m.FaceFile)).scalars()}
        assert len(rows) == 2 and any(r.error and "cannot identify" in r.error for r in rows.values())
    svc.wake(); assert svc.step() is False


def test_job_yields_to_a_running_chat_turn(svc_env):
    sf, cfg = svc_env
    gate = TurnGate(grace_s=0)
    svc = _svc(sf, cfg, FakeEngine(), gate)
    svc.set_enabled(True)
    with gate.busy():
        assert svc.status()["state"] in ("no_folders", "waiting")
        svc.add_folder("/p"); _nodes(sf, ["/p/a.jpg"])
        assert svc.status()["state"] == "waiting"
    assert svc.status()["state"] == "running"


def test_progress_status_counts(svc_env):
    sf, cfg = svc_env
    _nodes(sf, ["/p/a.jpg", "/p/b.jpg"])
    eng = FakeEngine({"/p/a.jpg": [face(sample(identity(1), 1)), face(sample(identity(2), 2))]})
    svc = _svc(sf, cfg, eng)
    assert svc.status()["state"] == "off"
    svc.set_enabled(True); svc.add_folder("/p")
    st = svc.status()
    assert (st["photos"], st["analysed"], st["pending"]) == (2, 0, 2)
    svc.step(); svc._count_cache = None
    st = svc.status()
    assert st["analysed"] == 1 and st["faces"] == 2
    svc.step(); svc._count_cache = None
    assert svc.status()["state"] == "idle"


def test_folder_removed_mid_analysis_is_not_stored(svc_env):
    sf, cfg = svc_env
    _nodes(sf, ["/p/a.jpg"])

    class Racy(FakeEngine):
        def analyse(self, path):
            svc.remove_folder("/p")                          # user opts out while we work
            return super().analyse(path)
    eng = Racy({"/p/a.jpg": [face(sample(identity(1), 1))]})
    svc = _svc(sf, cfg, eng)
    svc.set_enabled(True); svc.add_folder("/p")
    svc.step()
    with sf() as s:
        assert s.execute(select(func.count()).select_from(m.Face)).scalar_one() == 0


def test_delete_all_through_the_service(svc_env, tmp_path):
    sf, cfg = svc_env
    _nodes(sf, ["/p/a.jpg"])
    svc = _svc(sf, cfg, FakeEngine({"/p/a.jpg": [face(sample(identity(1), 1))]}))
    svc.set_enabled(True); svc.add_folder("/p"); svc.step()
    assert list((tmp_path / "crops").rglob("*.jpg"))
    assert svc.delete_all() == {"faces": 1, "groups": 1}
    assert not (tmp_path / "crops").exists()
    assert svc.status()["state"] == "off"
