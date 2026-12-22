"""HTTP routes for the offline face library (People view in the Library).
All of it is local; nothing here is exported, synced or sent anywhere."""
from __future__ import annotations

from urllib.parse import quote

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, select

from io_assistant.db import models as m
from io_assistant.faces import store
from io_assistant.faces.worker import FaceService
from io_assistant.files.gallery import media_item

__all__ = ["register"]

_MAX_PHOTOS = 400


class EnableIn(BaseModel):
    enabled: bool


class FolderIn(BaseModel):
    path: str


class PauseIn(BaseModel):
    paused: bool = True


class NameIn(BaseModel):
    name: str | None = None
    person_id: int | None = None
    create: bool = False          # a new person even if the name looks familiar


class MergeIn(BaseModel):
    into: int


class HideIn(BaseModel):
    hidden: bool = True


class MoveIn(BaseModel):
    cluster_id: int


class DeleteIn(BaseModel):
    confirm: bool = False


def register(app: FastAPI, factory, config, *, gate, file_gate, start: bool) -> FaceService:
    svc = FaceService(factory, config.faces, gate=gate)
    app.state.faces = svc
    cfg = config.faces
    with factory() as s:
        if store.is_enabled(s) and start:
            svc.start()                       # nothing starts unless the user switched it on
    app.state.stoppers.append(svc.stop)

    def _enabled_start(on: bool):
        if on and start:
            svc.start()

    def _cluster(s, cid: int) -> m.FaceCluster:
        c = s.get(m.FaceCluster, cid)
        if c is None:
            raise HTTPException(status_code=404, detail="no such group")
        return c

    def _photo(s, n) -> dict:
        d = media_item(s, n).model_dump(mode="json")
        if not d["thumb_url"]:          # GET /files/thumb makes it on first request
            d["thumb_url"] = f"/files/thumb?path={quote(n.path)}"
        return d

    def _person_name(s, pid):
        p = s.get(m.Person, pid) if pid else None
        return p.canonical_name if p else None

    @app.get("/faces/status")
    def faces_status():
        return svc.status()

    @app.post("/faces/enable")
    def faces_enable(body: EnableIn):
        svc.set_enabled(body.enabled)
        _enabled_start(body.enabled)
        return svc.status()

    @app.post("/faces/pause")
    def faces_pause(body: PauseIn):
        svc.pause(body.paused)
        return svc.status()

    @app.post("/faces/models/download")
    def faces_models_download():
        svc.download_models()
        return svc.status()

    @app.post("/faces/folders")
    def faces_folder_add(body: FolderIn):
        target = file_gate.resolve(body.path)
        key = file_gate.key(target)
        with factory() as s:
            node = s.execute(select(m.FileNode).where(m.FileNode.path_key == key,
                                                      m.FileNode.kind == "dir")).scalar_one_or_none()
            if node is None:
                raise HTTPException(status_code=400,
                                    detail="Add this folder to your file library first.")
        svc.add_folder(str(target))
        return svc.status()

    @app.delete("/faces/folders")
    def faces_folder_remove(body: FolderIn):
        target = file_gate.resolve(body.path)
        removed = svc.remove_folder(str(target))
        return {"removed_faces": removed, **svc.status()}

    @app.get("/faces/people")
    def faces_people():
        with factory() as s:
            if not store.folders(s):
                return {"people": [], "hidden": [], "other_faces": 0}
            rows = s.execute(
                select(m.FaceCluster, func.count(func.distinct(m.Face.file_id)))
                .join(m.Face, m.Face.cluster_id == m.FaceCluster.id)
                .group_by(m.FaceCluster.id)).all()
            names = {p.id: p.canonical_name for p in s.execute(select(m.Person)).scalars()}
            people, hidden, other = [], [], 0
            for c, photos in rows:
                item = {"cluster_id": c.id, "person_id": c.person_id,
                        "name": names.get(c.person_id), "faces": c.n_faces, "photos": photos,
                        "cover_url": f"/faces/crop/{c.cover_face_id}" if c.cover_face_id else None}
                if c.hidden:
                    hidden.append(item)
                elif c.n_faces < cfg.min_group_faces and c.person_id is None:
                    other += c.n_faces
                else:
                    people.append(item)
            people.sort(key=lambda i: (i["name"] is None, -i["photos"], i["cluster_id"]))
            return {"people": people, "hidden": hidden, "other_faces": other}

    @app.get("/faces/clusters/{cid}")
    def faces_cluster(cid: int):
        with factory() as s:
            c = _cluster(s, cid)
            faces = s.execute(select(m.Face, m.FileNode).join(m.FileNode, m.FileNode.id == m.Face.file_id)
                              .where(m.Face.cluster_id == cid)).all()
            when = lambda n: n.captured_at or n.mtime or n.created_at  # noqa: E731
            nodes, seen = [], set()
            for _, n in sorted(faces, key=lambda fn: (when(fn[1]) is None, when(fn[1]) or 0), reverse=True):
                if n.id not in seen:
                    seen.add(n.id)
                    nodes.append(n)
            return {
                "cluster_id": c.id, "person_id": c.person_id, "name": _person_name(s, c.person_id),
                "hidden": c.hidden, "faces_count": c.n_faces, "photos_count": len(nodes),
                "faces": [{"id": f.id, "crop_url": f"/faces/crop/{f.id}", "path": n.path,
                           "locked": f.locked} for f, n in faces[:120]],
                "photos": [_photo(s, n) for n in nodes[:_MAX_PHOTOS]],
            }

    @app.get("/faces/crop/{face_id}")
    def faces_crop(face_id: int):
        p = store.crop_file(svc.crops_dir, face_id)
        if not p.is_file():
            raise HTTPException(status_code=404, detail="no crop")
        return FileResponse(str(p), media_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/faces/known-people")
    def faces_known_people():
        with factory() as s:
            return {"people": [{"id": p.id, "name": p.canonical_name}
                               for p in s.execute(select(m.Person).order_by(m.Person.canonical_name)).scalars()]}

    @app.post("/faces/clusters/{cid}/name")
    def faces_name(cid: int, body: NameIn):
        with svc.lock, factory() as s:
            _cluster(s, cid)
            try:
                if body.person_id is not None:
                    p = store.name_cluster(s, cid, person_id=body.person_id)
                else:
                    if not (body.name or "").strip():
                        raise HTTPException(status_code=400, detail="Type a name.")
                    ch = store.match_people(s, body.name)
                    if ch.status == "new" or body.create:
                        p = store.name_cluster(s, cid, new_name=body.name)
                    elif ch.status == "exact":
                        p = store.name_cluster(s, cid, person_id=ch.people[0].id)
                    else:
                        raise HTTPException(status_code=409, detail={
                            "message": f"Is this one of the people IO already knows?",
                            "candidates": [{"id": x.id, "name": x.canonical_name} for x in ch.people]})
            except store.FaceError as e:
                raise HTTPException(status_code=400, detail=str(e))
            survivor = s.execute(select(m.FaceCluster.id).where(m.FaceCluster.person_id == p.id)).scalar_one()
            s.commit()
            return {"ok": True, "person": {"id": p.id, "name": p.canonical_name}, "cluster_id": survivor}

    def _fix(fn):
        try:
            return fn()
        except store.FaceError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/faces/clusters/{cid}/merge")
    def faces_merge(cid: int, body: MergeIn):
        with svc.lock, factory() as s:
            _fix(lambda: store.merge_clusters(s, body.into, cid))
            s.commit()
            return {"ok": True, "cluster_id": body.into}

    @app.post("/faces/clusters/{cid}/hide")
    def faces_hide(cid: int, body: HideIn):
        with svc.lock, factory() as s:
            _fix(lambda: store.hide_cluster(s, cid, body.hidden))
            s.commit()
            return {"ok": True}

    @app.post("/faces/faces/{fid}/reject")
    def faces_reject(fid: int):
        with svc.lock, factory() as s:
            new = _fix(lambda: store.reject_face(s, fid, cfg))
            s.commit()
            return {"ok": True, "cluster_id": new}

    @app.post("/faces/faces/{fid}/move")
    def faces_move(fid: int, body: MoveIn):
        with svc.lock, factory() as s:
            _fix(lambda: store.move_face(s, fid, body.cluster_id))
            s.commit()
            return {"ok": True}

    @app.delete("/faces")
    def faces_delete_all(body: DeleteIn):
        if not body.confirm:
            raise HTTPException(status_code=400, detail="Confirm to delete all face data.")
        out = svc.delete_all()
        return {**svc.status(), "ok": True, "deleted_faces": out["faces"], "deleted_groups": out["groups"]}

    return svc
