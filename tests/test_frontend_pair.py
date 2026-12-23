import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
TS = {"ip": "100.101.102.103", "kind": "tailscale", "label": "Tailscale", "listening": False}
LAN = {"ip": "192.168.1.20", "kind": "lan", "label": "Local network (wlo1)", "listening": False}


def _view(status, ip=None) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    script = (
        f"import {{ pairView }} from {json.dumps((FRONTEND / 'pair.js').as_uri())};"
        f"console.log(JSON.stringify(pairView({json.dumps(status)}, {json.dumps(ip)})));"
    )
    r = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _s(**kw):
    return {"token_set": False, "port": 8765, "addresses": [TS, LAN], "loopback_only": True,
            "pending_host": "", "needs_restart": False, **kw}


def test_unavailable():
    assert _view(None)["state"] == "error"


def test_no_network_says_to_install_tailscale():
    v = _view(_s(addresses=[]))
    assert v["state"] == "none" and "Install Tailscale" in v["text"]


def test_loopback_only_asks_before_exposing_and_defaults_to_tailscale():
    v = _view(_s())
    assert v["state"] == "allow" and v["ip"] == TS["ip"] and v["text"] == "Phone access is off."


def test_lan_choice_is_still_selectable():
    assert _view(_s(), LAN["ip"])["ip"] == LAN["ip"]


def test_allowed_but_not_restarted():
    v = _view(_s(pending_host=TS["ip"], needs_restart=True, token_set=True))
    assert v["state"] == "restart" and "Restart IO" in v["text"]


def test_listening_is_ready_and_the_text_is_one_short_line():
    v = _view(_s(addresses=[{**TS, "listening": True}, LAN], token_set=True, loopback_only=False))
    assert v["state"] == "ready" and v["text"] == "Scan with your phone's camera."


def test_phone_app_link_is_static_and_points_at_the_releases_page():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    script = (
        f"import {{ PHONE_APP_URL, PHONE_APP_HINT }} from {json.dumps((FRONTEND / 'pair.js').as_uri())};"
        "console.log(JSON.stringify([PHONE_APP_URL, PHONE_APP_HINT]));"
    )
    r = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    url, hint = json.loads(r.stdout)
    assert url == "https://github.com/Aashir-Adnan/IO/releases"
    assert "installs and pairs" in hint


def test_pair_panel_renders_the_link_and_readme_mentions_it():
    comp = (FRONTEND / "components" / "pair.js").read_text()
    assert "Get the phone app" in comp and "PHONE_APP_URL" in comp
    assert "pairShow" in comp and "Show pairing QR" not in comp   # drawn on open, no click
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text()
    assert "https://github.com/Aashir-Adnan/IO/releases" in readme
    assert "android.apk" in readme and "doesn't download it" in readme
