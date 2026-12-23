import json

from fastapi.testclient import TestClient

from io_assistant.service.app import create_app
from io_assistant.service.ui_prefs import load, save


def test_missing_file_means_the_tour_has_not_been_seen(tmp_path):
    assert load(tmp_path / "ui.json")["tour_seen"] is False


def test_save_then_load_round_trips(tmp_path):
    p = tmp_path / "sub" / "ui.json"
    save(p, {"tour_seen": True})
    assert load(p)["tour_seen"] is True


def test_a_corrupt_file_is_treated_as_missing(tmp_path):
    p = tmp_path / "ui.json"
    p.write_text("{nope")
    assert load(p)["tour_seen"] is False


def test_unknown_keys_are_dropped(tmp_path):
    p = tmp_path / "ui.json"
    p.write_text(json.dumps({"tour_seen": True, "evil": "x"}))
    assert load(p)["tour_seen"] is True


def test_endpoints_persist_the_tour_flag(config, tmp_path):
    app = create_app(config, orchestrator=object(), engine=object(),
                     conversations=object(), voice=object())
    app.state.ui_prefs_path = tmp_path / "ui.json"
    with TestClient(app) as c:
        assert c.get("/ui/prefs").json()["tour_seen"] is False
        assert c.put("/ui/prefs", json={"tour_seen": True}).json()["tour_seen"] is True
        assert c.get("/ui/prefs").json()["tour_seen"] is True
        assert c.put("/ui/prefs", json={"tour_seen": "maybe"}).status_code == 422
    assert json.loads((tmp_path / "ui.json").read_text())["tour_seen"] is True


def test_a_partial_put_keeps_the_other_flags(config, tmp_path):
    app = create_app(config, orchestrator=object(), engine=object(),
                     conversations=object(), voice=object())
    app.state.ui_prefs_path = tmp_path / "ui.json"
    save(tmp_path / "ui.json", {"wake_enabled": False})
    with TestClient(app) as c:
        out = c.put("/ui/prefs", json={"tour_seen": True}).json()
    assert out["tour_seen"] is True and out["wake_enabled"] is False


def test_the_file_location_comes_from_config(config, tmp_path):
    cfg = config.model_copy(update={"ui": config.ui.model_copy(update={"prefs_path": str(tmp_path / "x.json")})})
    app = create_app(cfg, orchestrator=object(), engine=object(),
                     conversations=object(), voice=object())
    assert app.state.ui_prefs_path == tmp_path / "x.json"


def test_sidebar_choice_round_trips(tmp_path):
    p = tmp_path / "ui.json"
    save(p, {"tour_seen": True, "sidebar": "rail"})
    got = load(p)
    assert got["tour_seen"] is True and got["sidebar"] == "rail"
