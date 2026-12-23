"""Settings categories (frontend/settingsmap.js): one open at a time, and the
collapsed row's status dot comes from the connection / update state."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
node = shutil.which("node")
pytestmark = pytest.mark.skipif(node is None, reason="node not installed")


def _run(body: str):
    js = (f"import * as m from {json.dumps((FRONTEND / 'settingsmap.js').as_uri())};\n"
          f"console.log(JSON.stringify((() => {{ {body} }})()));")
    r = subprocess.run([node, "--input-type=module", "-e", js], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_all_collapsed_by_default_and_ids_unique():
    ids = _run("return m.CATEGORIES.map(c => c.id)")
    assert len(ids) == len(set(ids)) and {"account", "voice", "phone", "updates", "advanced"} <= set(ids)
    assert _run("return m.toggle(null, 'voice')") == "voice"


def test_accordion_opens_one_and_second_click_closes():
    assert _run("return m.toggle('voice', 'account')") == "account"
    assert _run("return m.toggle('voice', 'voice')") is None


def test_attention_when_something_can_be_connected_or_is_broken():
    assert _run("return m.needsAttention({canSignIn: true})")
    assert _run("return m.needsAttention({canConnect: true})")
    assert _run("return m.needsAttention({state: 'error'})")
    assert _run("return m.needsAttention({canApply: true})")
    assert not _run("return m.needsAttention({state: 'ok', canSignOut: true})")
    assert not _run("return m.needsAttention({text: 'Sync is unavailable.', state: 'off'})")


def test_row_dot_attention_beats_ok_beats_none():
    assert _run("return m.rowDot([{state:'ok', canSignOut:true}, {canConnect:true}])") == "attn"
    assert _run("return m.rowDot([{state:'ok', canSignOut:true}, {state:'off'}])") == "ok"
    assert _run("return m.rowDot([{state:'off'}, {}])") == ""
    assert _run("return m.rowDot([])") == ""


def test_connected_means_something_can_be_disconnected():
    assert _run("return m.isConnected({canDisconnect: true})")
    assert _run("return m.isConnected({canSignOut: true})")
    assert not _run("return m.isConnected({canConnect: true})")
