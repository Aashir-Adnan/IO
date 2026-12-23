import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


def _run(expr: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    script = (f"import * as d from {json.dumps((FRONTEND / 'drive.js').as_uri())};"
              f"console.log(JSON.stringify({expr}));")
    r = subprocess.run([node, "--input-type=module", "-e", script],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _msg(status):
    return _run(f"d.driveMessage({json.dumps(status)})")


def _s(**kw):
    return {"configured": True, "connected": True, "connecting": False,
            "needs_reconsent": False, "error": None, **kw}


def test_unreachable_status():
    assert _msg(None)["canConnect"] is False


def test_not_set_up_shows_the_guide_and_no_button():
    m = _msg(_s(configured=False, connected=False))
    assert m["state"] == "setup" and m["showGuide"] and not m["canConnect"]
    assert "config.local.toml" in m["text"]


def test_not_connected_offers_the_clearly_labelled_button():
    m = _msg(_s(connected=False))
    assert m["canConnect"] and m["connectLabel"] == "Connect Drive files" and not m["canDisconnect"]


def test_connecting_is_busy():
    m = _msg(_s(connected=False, connecting=True))
    assert m["busy"] and not m["canConnect"]


def test_connected_and_reconsent():
    m = _msg(_s())
    assert m["state"] == "on" and m["canDisconnect"] and not m["canConnect"]
    assert "IO uploads" in m["text"] and "Allow" in m["text"]
    m = _msg(_s(needs_reconsent=True))
    assert m["connectLabel"] == "Reconnect Drive files" and m["canDisconnect"]


def test_errors_are_appended():
    assert "window closed" in _msg(_s(connected=False, error="window closed"))["text"]


def test_setup_steps_cover_the_guide():
    steps = _run("d.DRIVE_STEPS")
    assert len(steps) == 5
    text = " ".join(x["title"] + x["body"] for x in steps)
    for needle in ("Drive API", "In production", "Desktop", "client_secret", "7 days"):
        assert needle in text
