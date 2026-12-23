import pytest
from sqlalchemy import text
from fastapi.testclient import TestClient

from tests.conftest import requires_db, StubEmbedder
from io_assistant.service.app import create_app
from io_assistant.config import FilesConfig


def _wipe_files(engine):
    with engine.begin() as conn:
        conn.execute(text(
            "TRUNCATE file_entity_links, file_edges, file_chunks, file_nodes "
            "RESTART IDENTITY CASCADE"
        ))


@pytest.fixture
def client_files(config, engine, tmp_path, fake_backend):
    config.files = FilesConfig(enabled=True, allowlist_roots=[str(tmp_path)])
    (tmp_path / "a.md").write_text("# A\nsome notes about pets")
    app = create_app(config, engine=engine)
    app.state.orchestrator._backend = fake_backend
    # keep the background indexer off the network in tests
    iq = app.state.index_queue
    if iq is not None:
        iq._indexer._backend = fake_backend
        iq._indexer._embed = StubEmbedder()
    _wipe_files(engine)
    with TestClient(app) as c:
        c.tmp = tmp_path
        yield c
    _wipe_files(engine)


@requires_db
def test_routes_404_when_disabled(config, engine):
    config.files = FilesConfig(enabled=False)
    with TestClient(create_app(config, engine=engine)) as c:
        assert c.get("/files").status_code == 404


@requires_db
def test_register_and_list(client_files):
    r = client_files.post("/files", json={"path": str(client_files.tmp)})
    assert r.status_code == 200 and r.json()["discovered"] == 1
    lst = client_files.get("/files").json()
    assert lst["enabled"] is True and lst["roots"]


@requires_db
def test_register_rejects_nonexistent_path(client_files):
    r = client_files.post("/files", json={"path": str(client_files.tmp / "no" / "such")})
    assert r.status_code == 400


@requires_db
def test_register_outside_allowlist_is_allowed(client_files, tmp_path):
    # Explicit registration self-authorizes — allowlist_roots only gate
    # phrase-resolved / implicit access.
    outside = tmp_path.parent / "io-outside-root"
    outside.mkdir(exist_ok=True)
    (outside / "note.md").write_text("hi")
    r = client_files.post("/files", json={"path": str(outside)})
    assert r.status_code == 200
    # and it's now readable
    c = client_files.get("/files/content", params={"path": str(outside / "note.md")})
    assert c.status_code == 200


@requires_db
def test_content_endpoint(client_files):
    client_files.post("/files", json={"path": str(client_files.tmp)})
    r = client_files.get("/files/content", params={"path": str(client_files.tmp / "a.md")})
    assert r.status_code == 200 and "pets" in r.json()["text"]


@requires_db
def test_forget(client_files):
    client_files.post("/files", json={"path": str(client_files.tmp)})
    r = client_files.request("DELETE", "/files", json={"path": str(client_files.tmp)})
    assert r.status_code == 200 and r.json()["forgotten"] >= 2


@requires_db
def test_text_endpoint_opens_odd_files_by_content_and_refuses_binary(client_files):
    d = client_files.tmp
    (d / "Makefile").write_text("all:\n\techo hi\n")
    (d / "notes.weird").write_bytes(b"\xef\xbb\xbfcaf\xc3\xa9 notes\r\n")
    (d / "pic.txt").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 200)
    client_files.post("/files", json={"path": str(d)})
    r = client_files.get("/files/text", params={"path": str(d / "Makefile")})
    assert r.status_code == 200 and "echo hi" in r.json()["text"]
    r = client_files.get("/files/text", params={"path": str(d / "notes.weird")})
    assert r.json()["text"] == "café notes\n"
    assert client_files.get("/files/text", params={"path": str(d / "pic.txt")}).status_code == 415
    (d / "big.txt").write_text("x" * 5000)
    r = client_files.get("/files/text", params={"path": str(d / "big.txt"), "max_bytes": 1000})
    assert r.json()["truncated"] is True


@requires_db
def test_register_big_folder_still_adds_and_lists(client_files, config):
    # a picked folder over the per-registration cap must not 500: the root is
    # added and listed, the first `cap` files are indexed.
    config.files.max_files_per_registration = 2
    for i in range(5):
        (client_files.tmp / f"n{i}.md").write_text("x")
    r = client_files.post("/files", json={"path": str(client_files.tmp)})
    assert r.status_code == 200, r.text
    assert r.json()["discovered"] == 2
    assert str(client_files.tmp) in [x["path"] for x in client_files.get("/files").json()["roots"]]


@requires_db
@pytest.mark.parametrize("make", ["dot", "trail", "unicode", "symlink", "excluded_name"])
def test_picked_folder_variants_register(client_files, make):
    t = client_files.tmp
    d = {"dot": t / ".hidden dir", "trail": t / "plain", "unicode": t / "Fotos ünï 写真",
         "symlink": t / "real", "excluded_name": t / ".venv"}[make]
    d.mkdir()
    (d / "a.md").write_text("x")
    path = str(d) + ("/" if make == "trail" else "")
    if make == "symlink":
        (t / "link").symlink_to(d)
        path = str(t / "link")
    r = client_files.post("/files", json={"path": path})
    assert r.status_code == 200, r.text
    assert str(d) in [x["path"] for x in client_files.get("/files").json()["roots"]]
