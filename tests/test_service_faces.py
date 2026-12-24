"""The People routes + the chat precheck, end to end with a fake engine."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from io_assistant.config import FilesConfig
from io_assistant.db import models as m
from io_assistant.db.base import make_session_factory
from io_assistant.orchestrator import Orchestrator
from io_assistant.service.app import create_app
from tests.conftest import requires_db
from tests.faces_helpers import FakeEngine, face, identity, sample

pytestmark = requires_db


class _Models:
    _assets: dict = {}
    def ready(self): return True
    def path(self, k): return None
    def total_bytes(self): return 0


def _wipe(engine):
    with engine.begin() as c:
        for t in ("face_exclusions", "faces", "face_files", "face_clusters", "face_folders",
                  "face_settings", "file_tags", "file_nodes", "people"):
            c.exec_driver_sql(f"TRUNCATE {t} RESTART IDENTITY CASCADE")


@pytest.fixture
def client(config, engine, tmp_path, fake_backend):
    config.files = FilesConfig(enabled=True, allowlist_roots=[str(tmp_path)])
    config.faces.crops_dir = str(tmp_path / "crops")
    config.faces.throttle = 0.0
    _wipe(engine)
    # backend= so the router/planner/query pipeline get the fake too (setting
    # `_backend` afterwards leaves them on a real LocalBackend → needs Ollama).
    orch = Orchestrator(config, session_factory=make_session_factory(engine), backend=fake_backend)
    app = create_app(config, orchestrator=orch, engine=engine)
    app.state.index_queue._indexer.index_path = lambda *a, **k: None   # we mark nodes indexed ourselves
    svc = app.state.faces
    svc.models = _Models()
    a, b = identity(1), identity(2)
    table = {}
    for i, (name, ids) in enumerate((("a1", [a]), ("a2", [a]), ("a3", [a]), ("ab", [a, b]), ("b1", [b]), ("b2", [b]))):
        p = tmp_path / "pics" / f"{name}.jpg"
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(b"x")
        table[str(p)] = [face(sample(x, i * 10 + j, 0.3)) for j, x in enumerate(ids)]
    svc._engine = FakeEngine(table)
    svc._engine_factory = lambda: svc._engine
    with TestClient(app) as c:
        c.tmp, c.svc, c.engine = tmp_path, svc, engine
        with app.state.engine.begin() as conn:
            pass
        yield c
    _wipe(engine)


def _setup(c):
    """Register + index the folder's nodes, opt the folder in, analyse all."""
    pics = c.tmp / "pics"
    assert c.post("/files", json={"path": str(pics)}).status_code == 200
    with c.engine.begin() as conn:      # the background indexer is off the table here: mark them indexed
        conn.exec_driver_sql("UPDATE file_nodes SET media_kind='image', content_hash='h' || id, status='ok' WHERE kind='file'")
    assert c.post("/faces/enable", json={"enabled": True}).status_code == 200
    r = c.post("/faces/folders", json={"path": str(pics)})
    assert r.status_code == 200, r.text
    while c.svc.step():
        pass


def test_status_off_by_default(client):
    st = client.get("/faces/status").json()
    assert st["enabled"] is False and st["state"] == "off" and st["faces"] == 0


def test_folder_must_be_in_the_library_first(client):
    client.post("/faces/enable", json={"enabled": True})
    r = client.post("/faces/folders", json={"path": str(client.tmp / "pics")})
    assert r.status_code == 400 and "library" in r.json()["detail"]


def test_people_grid_naming_and_photos(client):
    _setup(client)
    people = client.get("/faces/people").json()["people"]
    assert [p["photos"] for p in people] == [4, 3] and all(p["name"] is None for p in people)
    cid = people[0]["cluster_id"]
    assert client.post(f"/faces/clusters/{cid}/name", json={"name": "Areeba Khan"}).json()["person"]["name"] == "Areeba Khan"
    detail = client.get(f"/faces/clusters/{cid}").json()
    assert detail["name"] == "Areeba Khan" and detail["photos_count"] == 4
    assert detail["photos"][0]["thumb_url"] and detail["faces"][0]["crop_url"].startswith("/faces/crop/")
    assert client.get(detail["faces"][0]["crop_url"]).headers["content-type"] == "image/jpeg"
    assert client.get("/faces/people").json()["people"][0]["name"] == "Areeba Khan"


def test_naming_asks_when_ambiguous_then_links(client):
    _setup(client)
    with client.engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO people (canonical_name, aliases) VALUES ('Dan Smith','{}'),('Dan Lee','{}')")
    cid = client.get("/faces/people").json()["people"][0]["cluster_id"]
    r = client.post(f"/faces/clusters/{cid}/name", json={"name": "Dan"})
    assert r.status_code == 409 and {c["name"] for c in r.json()["detail"]["candidates"]} == {"Dan Smith", "Dan Lee"}
    pid = r.json()["detail"]["candidates"][0]["id"]
    ok = client.post(f"/faces/clusters/{cid}/name", json={"person_id": pid})
    assert ok.status_code == 200 and ok.json()["person"]["id"] == pid
    new = client.post(f"/faces/clusters/{client.get('/faces/people').json()['people'][1]['cluster_id']}/name",
                      json={"name": "Dan", "create": True})
    assert new.json()["person"]["name"] == "Dan"


def test_reject_move_hide_merge(client):
    _setup(client)
    ppl = client.get("/faces/people").json()["people"]
    big, small = ppl[0]["cluster_id"], ppl[1]["cluster_id"]
    face_id = client.get(f"/faces/clusters/{small}").json()["faces"][0]["id"]
    assert client.post(f"/faces/faces/{face_id}/reject").status_code == 200
    assert client.post(f"/faces/faces/{face_id}/move", json={"cluster_id": big}).status_code == 200
    assert client.post(f"/faces/clusters/{small}/hide", json={"hidden": True}).json()["ok"]
    assert client.get("/faces/people").json()["hidden"][0]["cluster_id"] == small
    assert client.post(f"/faces/clusters/{big}/merge", json={"into": big}).status_code == 400


def test_chat_answers_from_faces_only_for_named_people(client):
    _setup(client)
    r = client.post("/utterance", json={"text": "show me photos of Areeba", "source": "text"}).json()
    assert not any(c.get("kind") == "gallery" for c in r.get("cards", []))   # not named yet → falls through
    cid = client.get("/faces/people").json()["people"][0]["cluster_id"]
    client.post(f"/faces/clusters/{cid}/name", json={"name": "Areeba"})
    r = client.post("/utterance", json={"text": "show me photos of Areeba", "source": "text"}).json()
    assert "4 photos with Areeba" in r["text"] and r["cards"][0]["count"] == 4
    r = client.post("/utterance", json={"text": "how many photos do I have of Areeba?", "source": "text"}).json()
    assert r["text"] == "You have 4 photos with Areeba in them."


def test_delete_all_needs_confirm_and_clears_everything(client):
    _setup(client)
    assert client.request("DELETE", "/faces", json={"confirm": False}).status_code == 400
    out = client.request("DELETE", "/faces", json={"confirm": True}).json()
    assert out["deleted_faces"] == 7 and out["state"] == "off" and out["faces"] == 0
    assert not list((client.tmp / "crops").rglob("*")) if (client.tmp / "crops").exists() else True
    assert client.get("/faces/people").json()["people"] == []


def test_forgetting_a_folder_removes_its_crops(client):
    _setup(client)
    assert list((client.tmp / "crops").rglob("*.jpg"))
    assert client.request("DELETE", "/files", json={"path": str(client.tmp / "pics")}).status_code == 200
    assert not list((client.tmp / "crops").rglob("*.jpg"))
    with client.engine.connect() as c:
        assert c.exec_driver_sql("select count(*) from face_clusters").scalar() == 0
