"""Face data stays on the device: not in sync batches, not reachable by the
agent, not referenced by any module that exports or sends data."""
import gzip
import json
import re
from pathlib import Path

import numpy as np

import io_assistant
from io_assistant.config import FacesConfig
from io_assistant.db import models as m
from io_assistant.faces import store
from io_assistant.faces.engine import Analysis
from io_assistant.sync import codec
from io_assistant.sync.engine import SyncEngine
from io_assistant.sync.stores import FolderStore
from tests.conftest import requires_db
from tests.faces_helpers import face, identity, sample

PKG = Path(io_assistant.__file__).resolve().parent
FACE_TABLES = {"faces", "face_clusters", "face_files", "face_folders", "face_exclusions",
               "face_settings"}


def test_no_face_table_is_in_the_sync_wire_format():
    synced = {t for t, *_ in codec.TABLES} | {t for t, *_ in codec.LINKS}
    assert not (synced & FACE_TABLES)
    # a face is never reachable from a synced row's columns
    for t, model, _ in codec.TABLES:
        assert not [c for c in model.__table__.columns if "face" in c.name]


@requires_db
def test_sync_batches_contain_no_face_data(devices, tmp_path):
    sf = devices["a"]
    with sf() as s:
        p = m.Person(canonical_name="Maya", aliases=[])
        s.add(p)
        n = m.FileNode(path="/pics/maya.jpg", path_key="/pics/maya.jpg", kind="file",
                       media_kind="image", content_hash="h", status="ok")
        s.add(n)
        s.flush()
        store.add_folder(s, "/pics")
        store.set_enabled(s, True)
        emb = sample(identity(5), 1)
        store.ingest_file(s, n, Analysis(faces=[face(emb)]), FacesConfig(), tmp_path / "crops")
        store.name_cluster(s, s.query(m.FaceCluster).one().id, person_id=p.id)
        s.commit()
    eng = SyncEngine(sf, FolderStore(tmp_path / "sync"), "A")
    eng.push()
    eng.snapshot()
    blobs = [gzip.decompress(f.read_bytes()).decode()
             for f in (tmp_path / "sync").rglob("*.json.gz")]
    assert blobs, "the person row must have synced"
    text = "\n".join(blobs)
    assert "Maya" in text                                       # the person itself syncs…
    assert not re.search(r"face|crop|cluster|vec_sum", text, re.I)   # …nothing about faces does
    assert str(round(float(emb[0]), 4))[:6] not in text
    assert "/pics/maya.jpg" not in text


def test_only_the_faces_modules_touch_face_tables():
    allowed = {"faces", "service/faces.py", "db", "orchestrator.py"}
    pat = re.compile(r"\bm\.Face\w*|io_assistant\.faces|\bFaceCluster\b|face_clusters")
    bad = []
    for p in PKG.rglob("*.py"):
        rel = p.relative_to(PKG).as_posix()
        if rel.split("/")[0] in allowed or rel in allowed:
            continue
        if pat.search(p.read_text(encoding="utf-8")):
            bad.append(rel)
    assert not bad, f"face data must not reach: {bad}"        # sync/, mail/, coding/, backend/, importer/…


def test_faces_package_never_logs_or_calls_a_model_or_the_network():
    for p in (PKG / "faces").glob("*.py"):
        src = p.read_text(encoding="utf-8")
        assert not re.search(r"\blogging\b|\bprint\(", src), p.name
        assert not re.search(r"backend|ollama|anthropic|embedder", src, re.I), p.name
        if p.name != "assets.py":                               # the one sanctioned download
            assert "httpx" not in src and "requests" not in src and "urllib" not in src, p.name


def test_crops_and_models_live_in_the_private_data_dir_the_agent_cannot_read():
    from io_assistant.agent.fs import _io_private_dirs
    private = _io_private_dirs()[0]
    cfg = FacesConfig()
    for d in (cfg.crops_dir, cfg.models_dir):
        assert Path(d).expanduser().resolve().is_relative_to(private)
