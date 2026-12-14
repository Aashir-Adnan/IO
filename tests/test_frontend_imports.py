import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


def _call(fn, *args):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    script = (
        f"import * as m from {json.dumps((FRONTEND / 'imports.js').as_uri())};"
        f"console.log(JSON.stringify(m.{fn}(...{json.dumps(list(args))})));"
    )
    r = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_preview_summary():
    s = {"people": 14, "people_match": 3, "places": 6, "places_match": 0,
         "items": 0, "occasions": 1, "facts": 52}
    assert _call("previewSummary", s) == "14 people (3 match existing), 6 places, 1 date, 52 facts"
    assert _call("previewSummary", {"people": 1, "facts": 1}) == "1 person, 1 fact"


def test_job_messages():
    run = _call("jobMessage", {"service": "chatgpt", "status": "running",
                               "total_batches": 4, "done_batches": 1})
    assert run["busy"] and run["pct"] == 25 and "1 of 4 batches" in run["text"]
    ready = _call("jobMessage", {"service": "claude", "status": "ready",
                                 "stats": {"user_messages": 161, "kept": 12, "batches": 1}})
    assert ready["text"] == "Claude: kept 12 sentences from 161 messages (1 model call)."
    assert ready["canPreview"]
    done = _call("jobMessage", {"service": "gemini", "status": "committed",
                                "result": {"added": {"records": 3, "people": 1}}})
    assert done["text"] == "Added from Gemini: 3 facts, 1 new person." and done["canUndo"]
    assert _call("jobMessage", {"service": "gemini", "status": "paused", "error": "x"})["canResume"]


def test_commit_body_respects_ticks_and_sensitive_toggle():
    groups = {
        "people": [{"key": "person:sara", "checked": True}, {"key": "person:ali", "checked": True}],
        "facts": [
            {"key": "r0.0", "checked": True, "sensitive": False},
            {"key": "r0.1", "checked": False, "sensitive": True},
            {"key": "r0.2", "checked": False, "sensitive": False},
        ],
    }
    b = _call("commitBody", groups, {"person:ali": False, "r0.2": True, "r0.1": True}, False)
    assert b == {"excluded": ["person:ali"], "picked": ["r0.0", "r0.2"], "include_sensitive": False}
    b = _call("commitBody", groups, {"r0.1": True}, True)
    assert b["picked"] == ["r0.0", "r0.1"] and b["include_sensitive"] is True


def test_looks_like_export():
    assert _call("looksLikeExport", "chatgpt-export.zip")
    assert _call("looksLikeExport", "MyActivity.html")
    assert not _call("looksLikeExport", "photo.png")
