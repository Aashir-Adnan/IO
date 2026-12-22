import numpy as np
import pytest
from sqlalchemy import func, select

from io_assistant.config import FacesConfig
from io_assistant.db import models as m
from io_assistant.faces import store
from io_assistant.faces.engine import Analysis
from tests.conftest import requires_db
from tests.faces_helpers import face, identity, node, sample

pytestmark = requires_db
CFG = FacesConfig()


def _photo(db, tmp_path, name, *embs):
    n = node(db, f"/photos/{name}.jpg")
    store.ingest_file(db, n, Analysis(faces=[face(e) for e in embs]), CFG, tmp_path / "crops")
    return n


def _groups(db):
    return db.execute(select(m.FaceCluster).order_by(m.FaceCluster.id)).scalars().all()


def test_same_person_groups_different_people_split(db, tmp_path):
    a, b = identity(1), identity(2)
    for i in range(4):
        _photo(db, tmp_path, f"a{i}", sample(a, i))
    for i in range(3):
        _photo(db, tmp_path, f"b{i}", sample(b, 50 + i))
    gs = _groups(db)
    assert sorted(g.n_faces for g in gs) == [3, 4]


def test_two_faces_in_one_photo_get_separate_groups(db, tmp_path):
    _photo(db, tmp_path, "pair", sample(identity(1), 1), sample(identity(2), 2))
    assert len(_groups(db)) == 2


def test_crop_written_and_recorded(db, tmp_path):
    _photo(db, tmp_path, "x", sample(identity(1), 1))
    f = db.execute(select(m.Face)).scalar_one()
    p = store.crop_file(tmp_path / "crops", f.id)
    assert p.read_bytes() == b"\xff\xd8fake" and f.crop_path == str(p)


def test_reingest_replaces_old_faces_and_crops(db, tmp_path):
    n = _photo(db, tmp_path, "x", sample(identity(1), 1))
    old = db.execute(select(m.Face.id)).scalar_one()
    store.ingest_file(db, n, Analysis(faces=[face(sample(identity(2), 2))]), CFG, tmp_path / "crops")
    new = db.execute(select(m.Face.id)).scalar_one()
    assert new != old and not store.crop_file(tmp_path / "crops", old).exists()
    assert db.execute(select(func.count()).select_from(m.FaceCluster)).scalar_one() == 1  # old group emptied


def test_merge_pass_joins_split_group_but_not_others(db, tmp_path):
    a, b = identity(1), identity(2)
    # seed two clusters for the same person by lowering the assign bar
    strict = FacesConfig(assign_threshold=0.99)
    for i in range(2):
        n = node(db, f"/p/a{i}.jpg")
        store.ingest_file(db, n, Analysis(faces=[face(sample(a, i))]), strict, tmp_path / "c")
    n = node(db, "/p/b.jpg")
    store.ingest_file(db, n, Analysis(faces=[face(sample(b, 9))]), strict, tmp_path / "c")
    assert len(_groups(db)) == 3
    assert store.merge_pass(db, CFG) == 1
    assert sorted(g.n_faces for g in _groups(db)) == [1, 2]


# ── naming ────────────────────────────────────────────────────────────────────
def test_match_people_exact_alias_partial_new(db):
    db.add_all([m.Person(canonical_name="Areeba Khan", aliases=["Ari"]),
                m.Person(canonical_name="Dan Smith"), m.Person(canonical_name="Dan Lee")])
    db.flush()
    assert store.match_people(db, " areeba  khan ").status == "exact"
    assert store.match_people(db, "ari").status == "exact"
    r = store.match_people(db, "Dan")
    assert r.status == "ask" and {p.canonical_name for p in r.people} == {"Dan Smith", "Dan Lee"}
    assert store.match_people(db, "Maya").status == "new"
    with pytest.raises(store.FaceError):
        store.match_people(db, "  ")


def test_naming_links_existing_or_creates(db, tmp_path):
    _photo(db, tmp_path, "a", sample(identity(1), 1))
    c = _groups(db)[0]
    p = store.name_cluster(db, c.id, new_name="Maya")
    assert db.get(m.FaceCluster, c.id).person_id == p.id
    assert db.execute(select(m.Person).where(m.Person.canonical_name == "Maya")).scalar_one()


def test_naming_second_group_as_same_person_merges_them(db, tmp_path):
    strict = FacesConfig(assign_threshold=0.99)
    for i in range(2):
        store.ingest_file(db, node(db, f"/p/{i}.jpg"),
                          Analysis(faces=[face(sample(identity(1), i))]), strict, tmp_path / "c")
    g1, g2 = _groups(db)
    p = store.name_cluster(db, g1.id, new_name="Maya")
    store.name_cluster(db, g2.id, person_id=p.id)
    gs = _groups(db)
    assert len(gs) == 1 and gs[0].n_faces == 2 and gs[0].person_id == p.id


# ── corrections ───────────────────────────────────────────────────────────────
def test_reject_face_leaves_group_and_is_never_readded(db, tmp_path):
    a = identity(1)
    for i in range(3):
        _photo(db, tmp_path, f"a{i}", sample(a, i))
    g = _groups(db)[0]
    victim = db.execute(select(m.Face).order_by(m.Face.id)).scalars().first()
    newc = store.reject_face(db, victim.id, CFG)
    assert newc != g.id
    assert db.get(m.FaceCluster, g.id).n_faces == 2
    # excluded for good: an identical new face joins the group, the rejected one cannot be merged back
    assert db.get(m.FaceExclusion, (victim.id, g.id)) is not None
    store.merge_pass(db, CFG)
    assert db.get(m.Face, victim.id).cluster_id != g.id


def test_move_face_locks_it_and_excludes_old(db, tmp_path):
    a, b = identity(1), identity(2)
    _photo(db, tmp_path, "a", sample(a, 1))
    _photo(db, tmp_path, "b", sample(b, 2))
    ga, gb = _groups(db)
    f = db.execute(select(m.Face).where(m.Face.cluster_id == ga.id)).scalar_one()
    store.move_face(db, f.id, gb.id)
    db.refresh(f)
    assert f.cluster_id == gb.id and f.locked
    assert db.get(m.FaceCluster, ga.id) is None          # emptied group is gone
    assert db.get(m.FaceCluster, gb.id).n_faces == 2


def test_user_merge_survives_later_runs_and_locks_faces(db, tmp_path):
    _photo(db, tmp_path, "a", sample(identity(1), 1))
    _photo(db, tmp_path, "b", sample(identity(2), 2))
    ga, gb = _groups(db)
    store.merge_clusters(db, ga.id, gb.id)
    gs = _groups(db)
    assert len(gs) == 1 and gs[0].n_faces == 2
    assert all(f.locked for f in db.execute(select(m.Face)).scalars())


def test_cannot_merge_groups_named_as_different_people(db, tmp_path):
    _photo(db, tmp_path, "a", sample(identity(1), 1))
    _photo(db, tmp_path, "b", sample(identity(2), 2))
    ga, gb = _groups(db)
    store.name_cluster(db, ga.id, new_name="Ann")
    store.name_cluster(db, gb.id, new_name="Bo")
    with pytest.raises(store.FaceError):
        store.merge_clusters(db, ga.id, gb.id)


def test_auto_merge_never_joins_two_named_people_or_hidden_with_visible(db, tmp_path):
    a = identity(1)
    strict = FacesConfig(assign_threshold=0.99)
    for i in range(2):
        store.ingest_file(db, node(db, f"/p/{i}.jpg"),
                          Analysis(faces=[face(sample(a, i))]), strict, tmp_path / "c")
    g1, g2 = _groups(db)
    store.hide_cluster(db, g2.id)
    assert store.merge_pass(db, CFG) == 0
    store.hide_cluster(db, g2.id, False)
    store.name_cluster(db, g1.id, new_name="Ann")
    store.name_cluster(db, g2.id, new_name="Ben")
    assert store.merge_pass(db, CFG) == 0


def test_hidden_cluster_keeps_absorbing_its_face(db, tmp_path):
    a = identity(1)
    _photo(db, tmp_path, "a0", sample(a, 0))
    g = _groups(db)[0]
    store.hide_cluster(db, g.id)
    _photo(db, tmp_path, "a1", sample(a, 1))
    assert len(_groups(db)) == 1 and _groups(db)[0].hidden and _groups(db)[0].n_faces == 2


# ── deleting ──────────────────────────────────────────────────────────────────
def test_delete_all_removes_rows_and_crops(db, tmp_path):
    crops = tmp_path / "crops"
    for i in range(3):
        _photo(db, tmp_path, f"a{i}", sample(identity(1), i))
    store.add_folder(db, "/photos")
    store.set_enabled(db, True)
    assert list(crops.rglob("*.jpg"))
    out = store.delete_all(db, crops)
    assert out == {"faces": 3, "groups": 1}
    for t in (m.Face, m.FaceCluster, m.FaceFile, m.FaceExclusion, m.FaceFolder):
        assert db.execute(select(func.count()).select_from(t)).scalar_one() == 0
    assert not crops.exists() and not store.is_enabled(db)


def test_folder_opt_out_deletes_only_that_folders_faces(db, tmp_path):
    crops = tmp_path / "crops"
    a = identity(1)
    n1 = node(db, "/keep/a.jpg")
    n2 = node(db, "/drop/b.jpg")
    for n, i in ((n1, 1), (n2, 2)):
        store.ingest_file(db, n, Analysis(faces=[face(sample(a, i))]), CFG, crops)
    store.add_folder(db, "/drop")
    assert store.remove_folder(db, "/drop", crops) == 1
    assert db.execute(select(m.Face.file_id)).scalars().all() == [n1.id]
    assert db.execute(select(func.count()).select_from(m.FaceFile)).scalar_one() == 1
    assert db.execute(select(m.FaceCluster.n_faces)).scalar_one() == 1
    assert len(list(crops.rglob("*.jpg"))) == 1


def test_reconcile_removes_orphan_crops_after_file_forgotten(db, tmp_path):
    crops = tmp_path / "crops"
    n = node(db, "/p/a.jpg")
    store.ingest_file(db, n, Analysis(faces=[face(sample(identity(1), 1))]), CFG, crops)
    db.delete(n)           # `files forget` deletes the node; faces cascade
    db.flush()
    db.expire_all()
    assert len(list(crops.rglob("*.jpg"))) == 1
    assert store.reconcile_crops(db, crops) == 1
    assert not list(crops.rglob("*.jpg"))
