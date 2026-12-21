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


def test_no_network_says_how_to_get_one():
    v = _view(_s(addresses=[]))
    assert v["state"] == "none" and "Tailscale" in v["text"]


def test_loopback_only_asks_before_exposing_and_defaults_to_tailscale():
    v = _view(_s())
    assert v["state"] == "allow" and v["ip"] == TS["ip"]
    assert "only listens on this computer" in v["text"] and "next time IO starts" in v["text"]
    assert "tailnet" in v["note"]


def test_lan_choice_warns_about_wifi():
    v = _view(_s(), LAN["ip"])
    assert v["ip"] == LAN["ip"] and "Wi-Fi" in v["note"]


def test_allowed_but_not_restarted():
    v = _view(_s(pending_host=TS["ip"], needs_restart=True, token_set=True))
    assert v["state"] == "restart" and "reopen IO" in v["text"]


def test_listening_is_ready_to_show_the_qr():
    v = _view(_s(addresses=[{**TS, "listening": True}, LAN], token_set=True, loopback_only=False))
    assert v["state"] == "ready"
