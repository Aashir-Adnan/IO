"""Which replies IO speaks (frontend/speak.js) and the default that makes it all of them."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from io_assistant.config import UiConfig

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


def _js(expr: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    script = (f"import {{ shouldSpeakTyped, speakHint }} from {json.dumps((FRONTEND / 'speak.js').as_uri())};"
              f"console.log(JSON.stringify({expr}));")
    r = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_default_is_always():
    assert UiConfig().auto_speak == "always"
    app_js = (FRONTEND / "app.js").read_text()
    assert 'autoSpeak: "always"' in app_js     # the Settings dropdown shows the store's value


@pytest.mark.parametrize("mode,frame,voice,want", [
    ("always", {"type": "answer", "kind": "ack", "text": "Okay, I'll remind you to pay rent tomorrow. I've got you."}, False, True),
    ("always", {"type": "answer", "kind": "answer", "text": "You have 2 tasks."}, False, True),
    ("always", {"type": "answer", "kind": "answer", "text": "hi"}, True, False),        # voice turn: its own path
    ("always", {"type": "answer", "kind": "answer", "text": "  "}, False, False),       # cards only
    ("always", {"type": "answer", "kind": "answer", "text": None}, False, False),
    ("always", {"type": "answer", "kind": "error", "text": "Something broke"}, False, False),
    ("always", {"type": "error", "text": "boom"}, False, False),
    ("voice", {"type": "answer", "kind": "answer", "text": "hi"}, False, False),
    ("never", {"type": "answer", "kind": "answer", "text": "hi"}, False, False),
])
def test_should_speak_typed(mode, frame, voice, want):
    assert _js(f"shouldSpeakTyped({json.dumps(mode)}, {json.dumps(frame)}, {json.dumps(voice)})") is want


def test_speak_hint_is_never_silent_but_quiet_when_aborted():
    assert "one-time download" in _js('speakHint({status: 409})')
    assert "couldn't speak" in _js('speakHint({status: 503})')
    assert _js('speakHint({name: "AbortError"})') is None
    assert _js('speakHint(null)') is None
