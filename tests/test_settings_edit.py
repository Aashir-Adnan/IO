"""IO configuration from the Account panel: a whitelisted set of options,
written to the gitignored config.local.toml beside config.toml (never to the
shipped config.toml). Anything not on the list — database URL, service host,
remote token, OAuth secrets — cannot be changed from the UI."""
import tomllib

import pytest
from fastapi.testclient import TestClient

from io_assistant.service.app import create_app
from io_assistant.service.settings_edit import (
    EDITABLE, SettingsError, apply_changes, current_values,
)


def test_current_values_reads_the_live_config(config):
    vals = current_values(config)
    assert vals["agent.enabled"] == config.agent.enabled
    assert vals["backend.profile"] == config.backend.profile
    assert set(vals) == {f.key for f in EDITABLE}


def test_nothing_dangerous_is_editable():
    keys = {f.key for f in EDITABLE}
    for k in ("database_url", "service.host", "service.remote_token",
              "sync.client_secret", "sync.client_id", "updates.repo_dir"):
        assert k not in keys


def test_apply_writes_only_the_local_file_and_keeps_other_overrides(tmp_path):
    local = tmp_path / "config.local.toml"
    local.write_text('[sync]\nclient_id = "abc"\n\n[agent]\nmax_steps = 30\n')
    apply_changes(local, {"agent.enabled": True, "ui.name": 'Aa "quoted"', "web.enabled": False})
    data = tomllib.loads(local.read_text())
    assert data["sync"]["client_id"] == "abc"          # untouched
    assert data["agent"] == {"max_steps": 30, "enabled": True}
    assert data["ui"]["name"] == 'Aa "quoted"'
    assert data["web"]["enabled"] is False


@pytest.mark.parametrize("change", [
    {"database_url": "postgresql://evil"},
    {"service.remote_token": ""},
    {"backend.provider": "anthropic"},       # no longer editable
    {"backend.profile": "turbo"},            # not a choice
    {"agent.enabled": "yes"},                # wrong type
    {"ui.name": 5},
])
def test_apply_rejects_unknown_keys_bad_choices_and_types(tmp_path, change):
    local = tmp_path / "config.local.toml"
    with pytest.raises(SettingsError):
        apply_changes(local, change)
    assert not local.exists()


def _client(config, tmp_path):
    app = create_app(config, orchestrator=object(), engine=object(),
                     conversations=object(), voice=object())
    app.state.settings_path = tmp_path / "config.local.toml"
    return TestClient(app), app


def test_settings_routes_round_trip(config, tmp_path):
    c, app = _client(config, tmp_path)
    with c:
        body = c.get("/settings/config").json()
        assert body["restart_needed"] is False
        fields = {f["key"]: f for f in body["fields"]}
        assert "backend.provider" not in fields          # local is the only backend
        assert fields["agent.enabled"]["value"] == config.agent.enabled

        r = c.put("/settings/config", json={"agent.writes": False})
        assert r.status_code == 200 and r.json()["restart_needed"] is True
        assert tomllib.loads(app.state.settings_path.read_text())["agent"]["writes"] is False
        # the pending value is what the panel shows next time
        again = {f["key"]: f for f in c.get("/settings/config").json()["fields"]}
        assert again["agent.writes"]["value"] is False

        assert c.put("/settings/config", json={"service.host": "0.0.0.0"}).status_code == 400
