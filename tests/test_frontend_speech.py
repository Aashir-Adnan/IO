import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


def _node(expr: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    script = (f"import * as s from {json.dumps((FRONTEND / 'speech.js').as_uri())};"
              f"console.log(JSON.stringify({expr}));")
    r = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_take_lines_handles_chunks_split_anywhere():
    out = _node('s.takeLines(\'{"a":1}\\n{"b":\')')
    assert out == {"lines": [{"a": 1}], "rest": '{"b":'}
    out = _node('s.takeLines(\'{"a":1}\\n{"b":2}\\n\')')
    assert out["lines"] == [{"a": 1}, {"b": 2}] and out["rest"] == ""


def test_length_status_never_hides_an_overrun():
    ok = _node('s.lengthStatus("x".repeat(2000), 2000)')
    assert ok["over"] is False and ok["message"] == ""
    bad = _node('s.lengthStatus("x".repeat(2431), 2000)')
    assert bad["over"] is True
    assert "2,431" in bad["message"] and "2,000" in bad["message"] and "silently" in bad["message"]
