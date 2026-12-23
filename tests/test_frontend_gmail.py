import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


def _msg(status) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    script = (
        f"import {{ gmailMessage }} from {json.dumps((FRONTEND / 'gmail.js').as_uri())};"
        f"console.log(JSON.stringify(gmailMessage({json.dumps(status)})));"
    )
    r = subprocess.run([node, "--input-type=module", "-e", script],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _s(**kw):
    base = {"configured": True, "connected": True, "connecting": False,
            "needs_reconsent": False, "error": None}
    return {**base, **kw}


def test_connected_says_what_io_may_do():
    m = _msg(_s())
    assert m["canDisconnect"] and not m["canConnect"]
    assert "Allow" in m["text"]


def test_read_only_grant_offers_reconnect():
    m = _msg(_s(needs_reconsent=True))
    assert m["canConnect"] and m["connectLabel"] == "Reconnect Gmail" and m["canDisconnect"]


def test_not_set_up_has_no_button():
    m = _msg(_s(configured=False, connected=False))
    assert not m["canConnect"] and "config.local.toml" in m["text"]


def test_errors_are_shown_never_silent():
    m = _msg(_s(connected=False, error="window closed"))
    assert "window closed" in m["text"] and m["canConnect"]
    assert _msg(_s(connecting=True))["busy"] is True
    assert "Couldn't" in _msg(None)["text"]


def test_mail_gates_use_allow_and_dont_allow():
    js = (FRONTEND / "views" / "conversation.js").read_text()
    i_mail = js.index('frame.intent === "mail"')
    assert i_mail < js.index("choices.length >= 2")     # a numbered email body is not a choice list


def test_expired_token_says_reconnect_not_connected():
    m = _msg(_s(state="reconnect", reason="expired", needs_reconsent=True))
    assert m["connectLabel"] == "Reconnect Gmail" and "expired or revoked" in m["text"]


def test_not_set_up_shows_the_setup_guide():
    assert _msg(_s(configured=False))["showGuide"] is True
