from fastapi.testclient import TestClient

from tests.conftest import requires_db
from io_assistant.conversation.store import ConversationStore
from io_assistant.db import models as m
from io_assistant.galaxy.themes import ThemeStore, default_theme
from io_assistant.orchestrator import Orchestrator
from io_assistant.service.app import create_app


def _app(config, fake_backend, db, tmp_path):
    app = create_app(config, orchestrator=Orchestrator(
        config, session_factory=lambda: db, backend=fake_backend),
        engine=db.get_bind(), conversations=ConversationStore(lambda: db))
    app.state.galaxy_themes = ThemeStore(tmp_path / "galaxy.json")
    return app


@requires_db
def test_galaxy_get_put_delete(config, fake_backend, db, tmp_path):
    db.add(m.Person(canonical_name="Ammi", aliases=[], notes="my mother"))
    db.flush()
    with TestClient(_app(config, fake_backend, db, tmp_path)) as c:
        g = c.get("/galaxy").json()
        fam = next(p for p in g["planets"] if p["id"] == "family")
        assert fam["members"][0]["label"] == "Ammi"
        assert fam["theme"] == default_theme("family")

        t = {**default_theme("family"), "surface": "ice"}
        r0 = c.put("/galaxy/theme/family", json=t)
        assert r0.status_code == 200, r0.text
        assert r0.json()["theme"]["surface"] == "ice"
        g = c.get("/galaxy").json()
        assert next(p for p in g["planets"] if p["id"] == "family")["theme"]["surface"] == "ice"

        # collection ids carry a colon
        r = c.put("/galaxy/theme/collection:movie_to_watch", json=t)
        assert r.status_code == 200

        bad = c.put("/galaxy/theme/family", json={**t, "surface": "plasma"})
        assert bad.status_code == 422
        assert c.put("/galaxy/theme/..%2Fx", json=t).status_code in (400, 404)

        assert c.delete("/galaxy/theme/family").status_code == 200
        g = c.get("/galaxy").json()
        assert next(p for p in g["planets"] if p["id"] == "family")["theme"] == default_theme("family")


@requires_db
def test_restyle_through_chat_returns_a_galaxy_card(config, fake_backend, db, tmp_path):
    config.ui.galaxy_themes = str(tmp_path / "galaxy.json")
    fake_backend.set_theme({"glow": 0.9})     # never asked: the parser handles "blue"
    app = _app(config, fake_backend, db, tmp_path)
    with TestClient(app) as c:
        r = c.post("/utterance", json={"text": "make the family planet blue", "source": "text"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["cards"][0]["type"] == "galaxy_theme"
        assert body["cards"][0]["planet"] == "family"
        assert body["cards"][0]["theme"]["palette"]["primary"] == "#3b6cff"
        assert body["text"] == "Done — the Family planet is now blue."
        g = c.get("/galaxy").json()
    fam = next(p for p in g["planets"] if p["id"] == "family")["theme"]
    assert fam["glow"] == default_theme("family")["glow"] and fam["palette"]["primary"] == "#3b6cff"
