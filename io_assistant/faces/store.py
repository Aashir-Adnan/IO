"""Face library persistence + the deterministic rules around it.

Everything here is plain Python/SQL: settings, per-folder opt-in, adding
analysed faces and assigning them to clusters, merge passes, naming (linking a
cluster to a `people` row), and corrections (merge / not this person / move /
hide / delete). Corrections are remembered as constraints that later runs obey:

* cannot-link — `face_exclusions(face, cluster)`: a face the user took out of a
  cluster is never assigned or merged back into it.
* must-link — `faces.locked`: a face the user placed in a cluster (move,
  merge) is never moved by an automatic pass.
* two clusters named as different people, or one hidden and one not, never
  auto-merge.
"""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from sqlalchemy import delete, func, select, update

from io_assistant.db import models as m
from io_assistant.faces.cluster import best_cluster, plan_merges, unit

__all__ = [
    "is_enabled", "set_enabled", "folder_key", "under", "add_folder", "remove_folder",
    "folders", "active_roots", "ingest_file", "merge_pass", "name_cluster",
    "match_people", "merge_clusters", "reject_face", "move_face", "hide_cluster",
    "delete_all", "delete_folder_data", "reconcile_crops", "crop_file", "NameChoice",
    "FaceError",
]


class FaceError(ValueError):
    pass


_WIN = os.name == "nt"


def folder_key(path: str | Path) -> str:
    s = str(path).rstrip("/\\") or str(path)
    return s.lower() if _WIN else s


def under(path_key: str, root_key: str) -> bool:
    stem = root_key.rstrip("/\\")
    return path_key == stem or path_key.startswith((stem + os.sep, stem + "/"))


# ── settings & folders ────────────────────────────────────────────────────────
def _settings(session) -> m.FaceSettings:
    row = session.get(m.FaceSettings, 1)
    if row is None:
        row = m.FaceSettings(id=1, enabled=False)
        session.add(row)
        session.flush()
    return row


def is_enabled(session) -> bool:
    row = session.get(m.FaceSettings, 1)
    return bool(row and row.enabled)


def set_enabled(session, on: bool) -> None:
    _settings(session).enabled = bool(on)
    session.flush()


def folders(session) -> list[m.FaceFolder]:
    return list(session.execute(select(m.FaceFolder).order_by(m.FaceFolder.id)).scalars())


def active_roots(session) -> list[str]:
    """Opted-in folder keys — empty while the master switch is off."""
    if not is_enabled(session):
        return []
    return [f.path_key for f in folders(session)]


def add_folder(session, path: str | Path) -> m.FaceFolder:
    key = folder_key(path)
    row = session.execute(select(m.FaceFolder).where(m.FaceFolder.path_key == key)).scalar_one_or_none()
    if row is None:
        row = m.FaceFolder(path=str(path), path_key=key)
        session.add(row)
        session.flush()
    return row


def remove_folder(session, path: str | Path, crops_dir: str | Path) -> int:
    """Opt a folder out: its face data is deleted with it. Returns faces removed."""
    key = folder_key(path)
    row = session.execute(select(m.FaceFolder).where(m.FaceFolder.path_key == key)).scalar_one_or_none()
    n = delete_folder_data(session, key, crops_dir)
    if row is not None:
        session.delete(row)
    session.flush()
    return n


# ── crops ─────────────────────────────────────────────────────────────────────
def crop_file(crops_dir: str | Path, face_id: int) -> Path:
    return Path(crops_dir).expanduser() / str(face_id // 1000) / f"{face_id}.jpg"


def _unlink_crops(crops_dir, face_ids) -> None:
    for fid in face_ids:
        crop_file(crops_dir, fid).unlink(missing_ok=True)


def reconcile_crops(session, crops_dir: str | Path) -> int:
    """Delete crop files whose face row no longer exists (a forgotten folder, a
    re-hashed photo). Returns the number removed."""
    root = Path(crops_dir).expanduser()
    if not root.exists():
        return 0
    have = set(session.execute(select(m.Face.id)).scalars())
    gone = 0
    for p in root.glob("*/*.jpg"):
        try:
            fid = int(p.stem)
        except ValueError:
            continue
        if fid not in have:
            p.unlink(missing_ok=True)
            gone += 1
    for d in root.iterdir():
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()
    return gone


# ── clusters ─────────────────────────────────────────────────────────────────
def _vec(v) -> np.ndarray:
    return np.asarray(v, dtype=np.float64)


def _cluster_arrays(session):
    rows = session.execute(
        select(m.FaceCluster.id, m.FaceCluster.vec_sum, m.FaceCluster.n_faces)
        .order_by(m.FaceCluster.id)).all()
    ids = [r[0] for r in rows]
    sums = np.array([_vec(r[1]) for r in rows]) if rows else np.zeros((0, m.FACE_DIM))
    return ids, sums, [r[2] for r in rows]


def _recompute(session, cluster_id: int) -> None:
    """Exact vec_sum / n_faces / cover from the members; delete if empty."""
    c = session.get(m.FaceCluster, cluster_id)
    if c is None:
        return
    rows = session.execute(
        select(m.Face.id, m.Face.embedding, m.Face.score, m.Face.sharpness, m.Face.w)
        .where(m.Face.cluster_id == cluster_id)).all()
    if not rows:
        session.delete(c)
        session.flush()
        return
    c.vec_sum = np.sum([_vec(r[1]) for r in rows], axis=0)
    c.n_faces = len(rows)
    # the sharpest large confident face is the cover
    c.cover_face_id = max(rows, key=lambda r: (r[2] * min(r[4], 200) * (1 + min(r[3], 300) / 300), -r[0]))[0]
    session.flush()


def _excluded_for(session, face_id: int) -> set[int]:
    return set(session.execute(
        select(m.FaceExclusion.cluster_id).where(m.FaceExclusion.face_id == face_id)).scalars())


def _assign(session, face: m.Face, cfg, *, ids=None, sums=None) -> int:
    if ids is None:
        ids, sums, _ = _cluster_arrays(session)
    cid, _ = best_cluster(_vec(face.embedding), ids, sums, threshold=cfg.assign_threshold,
                          excluded=_excluded_for(session, face.id))
    if cid is None:
        c = m.FaceCluster(vec_sum=_vec(face.embedding), n_faces=1, cover_face_id=face.id)
        session.add(c)
        session.flush()
        cid = c.id
        face.cluster_id = cid
    else:
        c = session.get(m.FaceCluster, cid)
        c.vec_sum = _vec(c.vec_sum) + _vec(face.embedding)
        c.n_faces += 1
        face.cluster_id = cid
    session.flush()
    return cid


def _drop_faces_of_file(session, file_id: int, crops_dir) -> None:
    rows = session.execute(select(m.Face.id, m.Face.cluster_id).where(m.Face.file_id == file_id)).all()
    if not rows:
        return
    ids = [r[0] for r in rows]
    touched = {r[1] for r in rows if r[1] is not None}
    session.execute(delete(m.Face).where(m.Face.id.in_(ids)))
    _unlink_crops(crops_dir, ids)
    for cid in touched:
        _recompute(session, cid)


def ingest_file(session, node, analysis, cfg, crops_dir) -> list[int]:
    """Record one analysed photo: replace its old faces, store the new ones
    (embedding + crop on disk), assign each to a cluster. Returns face ids."""
    _drop_faces_of_file(session, node.id, crops_dir)
    session.execute(delete(m.FaceFile).where(m.FaceFile.file_id == node.id))
    out: list[int] = []
    for d in analysis.faces:
        f = m.Face(file_id=node.id, x=d.x, y=d.y, w=d.w, h=d.h, score=d.score,
                   sharpness=d.sharpness, embedding=np.asarray(d.embedding, dtype=np.float32))
        session.add(f)
        session.flush()
        if d.crop:
            p = crop_file(crops_dir, f.id)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(d.crop)
            f.crop_path = str(p)
        _assign(session, f, cfg)                      # re-reads centroids: earlier faces count
        out.append(f.id)
    session.add(m.FaceFile(file_id=node.id, content_hash=node.content_hash, n_faces=len(out)))
    session.flush()
    return out


def _forbidden_pairs(session) -> set[frozenset[int]]:
    cl = {r[0]: (r[1], r[2]) for r in session.execute(
        select(m.FaceCluster.id, m.FaceCluster.person_id, m.FaceCluster.hidden))}
    bad: set[frozenset[int]] = set()
    ids = sorted(cl)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            pa, ha = cl[a]
            pb, hb = cl[b]
            if (pa is not None and pb is not None and pa != pb) or ha != hb:
                bad.add(frozenset((a, b)))
    for fid, cid, own in session.execute(
            select(m.FaceExclusion.face_id, m.FaceExclusion.cluster_id, m.Face.cluster_id)
            .join(m.Face, m.Face.id == m.FaceExclusion.face_id)):
        if own is not None and own != cid:
            bad.add(frozenset((own, cid)))          # a face of `own` refuses `cid`
    return bad


def merge_pass(session, cfg) -> int:
    """Merge clusters whose centroids are ≥ merge_threshold apart, honouring the
    constraints. Returns the number of merges."""
    ids, sums, counts = _cluster_arrays(session)
    if len(ids) < 2:
        return 0
    plan = plan_merges(ids, sums, counts, threshold=cfg.merge_threshold,
                       forbidden=_forbidden_pairs(session))
    for keep, drop in plan:
        _absorb(session, keep, drop)
    return len(plan)


def _absorb(session, keep: int, drop: int) -> None:
    k, d = session.get(m.FaceCluster, keep), session.get(m.FaceCluster, drop)
    if k.person_id is None and d.person_id is not None:
        k.person_id = d.person_id
    session.execute(update(m.Face).where(m.Face.cluster_id == drop).values(cluster_id=keep))
    # exclusions that pointed at the dropped cluster now point at the survivor
    for ex in session.execute(select(m.FaceExclusion).where(m.FaceExclusion.cluster_id == drop)).scalars().all():
        has = session.get(m.FaceExclusion, (ex.face_id, keep))
        session.delete(ex)
        if has is None:
            session.flush()
            session.add(m.FaceExclusion(face_id=ex.face_id, cluster_id=keep))
    session.flush()
    session.expire_all()
    session.delete(session.get(m.FaceCluster, drop))
    session.flush()
    _recompute(session, keep)


# ── naming ────────────────────────────────────────────────────────────────────
def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip()).casefold()


@dataclass
class NameChoice:
    status: str                       # "exact" | "ask" | "new"
    people: list[m.Person]


def match_people(session, name: str) -> NameChoice:
    """Deterministic: an exact (case-insensitive) match on a person's name or
    alias links; a name that is only the first/last word of one or more
    people ("Dan" ~ "Dan Smith") is ambiguous and the user is asked; nothing
    ⇒ a new person."""
    n = _norm(name)
    if not n:
        raise FaceError("a name is required")
    everyone = list(session.execute(select(m.Person).order_by(m.Person.id)).scalars())
    exact = [p for p in everyone
             if n in {_norm(p.canonical_name), *(_norm(a) for a in (p.aliases or []))}]
    if len(exact) == 1:
        return NameChoice("exact", exact)
    if exact:
        return NameChoice("ask", exact)
    words = n.split()
    partial = [p for p in everyone
               if (w := _norm(p.canonical_name).split()) and len(w) > len(words)
               and (w[:len(words)] == words or w[-len(words):] == words)]
    return NameChoice("ask", partial) if partial else NameChoice("new", [])


def name_cluster(session, cluster_id: int, *, person_id: int | None = None,
                 new_name: str | None = None) -> m.Person:
    """Link the cluster to an existing person, or create one. If that person
    already has another cluster, the two are merged (it is one person)."""
    c = session.get(m.FaceCluster, cluster_id)
    if c is None:
        raise FaceError("no such group")
    if person_id is not None:
        p = session.get(m.Person, person_id)
        if p is None:
            raise FaceError("no such person")
    else:
        nm = re.sub(r"\s+", " ", (new_name or "").strip())
        if not nm:
            raise FaceError("a name is required")
        p = m.Person(canonical_name=nm)
        session.add(p)
        session.flush()
    others = [r for r in session.execute(
        select(m.FaceCluster.id).where(m.FaceCluster.person_id == p.id,
                                       m.FaceCluster.id != cluster_id)).scalars()]
    c.person_id = p.id
    session.flush()
    for oid in others:
        merge_clusters(session, cluster_id, oid)
    return p


def merge_clusters(session, keep: int, drop: int) -> None:
    """User merge: `drop` joins `keep`; moved faces become locked (must-link)."""
    if keep == drop:
        raise FaceError("pick two different groups")
    k, d = session.get(m.FaceCluster, keep), session.get(m.FaceCluster, drop)
    if k is None or d is None:
        raise FaceError("no such group")
    if k.person_id is not None and d.person_id is not None and k.person_id != d.person_id:
        raise FaceError("those groups are named as two different people")
    session.execute(update(m.Face).where(m.Face.cluster_id == drop).values(locked=True))
    session.execute(update(m.Face).where(m.Face.cluster_id == keep).values(locked=True))
    if k.hidden != d.hidden:
        k.hidden = k.hidden and d.hidden
    _absorb(session, keep, drop)


def reject_face(session, face_id: int, cfg) -> int | None:
    """"Not this person": out of its cluster, never back in; re-assigned
    elsewhere (usually a new group). Returns the new cluster id."""
    f = session.get(m.Face, face_id)
    if f is None:
        raise FaceError("no such face")
    old = f.cluster_id
    if old is not None:
        if session.get(m.FaceExclusion, (f.id, old)) is None:
            session.add(m.FaceExclusion(face_id=f.id, cluster_id=old))
        f.cluster_id = None
        f.locked = False
        session.flush()
        _recompute(session, old)
    return _assign(session, f, cfg)


def move_face(session, face_id: int, cluster_id: int) -> None:
    f, c = session.get(m.Face, face_id), session.get(m.FaceCluster, cluster_id)
    if f is None or c is None:
        raise FaceError("no such face or group")
    old = f.cluster_id
    if old == cluster_id:
        return
    f.cluster_id = cluster_id
    f.locked = True
    ex = session.get(m.FaceExclusion, (f.id, cluster_id))
    if ex is not None:
        session.delete(ex)
    session.flush()
    _recompute(session, cluster_id)
    if old is not None:
        if session.get(m.FaceExclusion, (f.id, old)) is None:
            session.add(m.FaceExclusion(face_id=f.id, cluster_id=old))
        _recompute(session, old)


def hide_cluster(session, cluster_id: int, hidden: bool = True) -> None:
    c = session.get(m.FaceCluster, cluster_id)
    if c is None:
        raise FaceError("no such group")
    c.hidden = hidden
    session.flush()


# ── deleting ──────────────────────────────────────────────────────────────────
def delete_all(session, crops_dir: str | Path, *, keep_switch: bool = False) -> dict:
    """Every face row and crop. Also turns the master switch off and clears the
    opted-in folders unless keep_switch."""
    n_faces = session.execute(select(func.count()).select_from(m.Face)).scalar_one()
    n_clusters = session.execute(select(func.count()).select_from(m.FaceCluster)).scalar_one()
    for t in (m.FaceExclusion, m.Face, m.FaceFile, m.FaceCluster):
        session.execute(delete(t))
    if not keep_switch:
        session.execute(delete(m.FaceFolder))
        _settings(session).enabled = False
    session.flush()
    root = Path(crops_dir).expanduser()
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    return {"faces": n_faces, "groups": n_clusters}


def delete_folder_data(session, root_key: str, crops_dir) -> int:
    rows = session.execute(
        select(m.Face.id, m.Face.cluster_id, m.FileNode.id, m.FileNode.path_key)
        .join(m.FileNode, m.FileNode.id == m.Face.file_id)).all()
    mine = [r for r in rows if under(r[3], root_key)]
    file_ids = {r[2] for r in mine}
    ledger = [r for r in session.execute(
        select(m.FaceFile.file_id, m.FileNode.path_key)
        .join(m.FileNode, m.FileNode.id == m.FaceFile.file_id)) if under(r[1], root_key)]
    fids = [r[0] for r in mine]
    touched = {r[1] for r in mine if r[1] is not None}
    if fids:
        session.execute(delete(m.Face).where(m.Face.id.in_(fids)))
        _unlink_crops(crops_dir, fids)
    lids = {r[0] for r in ledger} | file_ids
    if lids:
        session.execute(delete(m.FaceFile).where(m.FaceFile.file_id.in_(lids)))
    session.flush()
    for cid in touched:
        _recompute(session, cid)
    return len(fids)


def person_has_cluster(session, person_id: int) -> bool:
    """A face cluster is named after this person (name repair must not merge it away)."""
    return session.scalar(select(func.count()).select_from(m.FaceCluster).where(
        m.FaceCluster.person_id == person_id)) > 0
