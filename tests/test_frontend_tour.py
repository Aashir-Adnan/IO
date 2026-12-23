"""frontend/tour.js — the first-run walkthrough. Pure helpers run under node;
the DOM flow is in test_frontend_smoke.py (-m ui)."""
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
    script = (
        f"import * as m from {json.dumps((FRONTEND / 'tour.js').as_uri())};"
        f"console.log(JSON.stringify({expr}));"
    )
    r = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_the_tour_has_six_to_eight_short_steps():
    steps = _run("m.STEPS")
    assert 6 <= len(steps) <= 8
    for s in steps:
        assert s["id"] and s["title"] and s["body"]
        assert len(s["title"]) <= 40 and len(s["body"]) <= 220, s["id"]
        assert s.get("panel") in (None, "settings", "import", "phone")


def test_the_tour_covers_what_a_new_user_needs():
    ids = [s["id"] for s in _run("m.STEPS")]
    for need in ("talk", "memory", "tasks", "web", "import", "settings", "phone"):
        assert need in ids


def test_it_starts_only_when_the_flag_says_unseen():
    assert _run("m.shouldStart({ tour_seen: false })") is True
    assert _run("m.shouldStart({ tour_seen: true })") is False
    # no prefs (offline / older server): never nag
    assert _run("m.shouldStart(null)") is False


def test_caption_goes_below_a_target_with_room():
    p = _run("m.placeCaption({left:100,top:100,width:200,height:40}, {width:300,height:150}, {width:1200,height:800})")
    assert p["side"] == "below" and p["top"] > 140


def test_caption_goes_above_a_target_near_the_bottom():
    p = _run("m.placeCaption({left:100,top:700,width:400,height:50}, {width:300,height:150}, {width:1200,height:800})")
    assert p["side"] == "above" and p["top"] + 150 <= 700


def test_caption_stays_inside_the_window():
    p = _run("m.placeCaption({left:1150,top:100,width:40,height:40}, {width:300,height:150}, {width:1200,height:800})")
    assert p["left"] + 300 <= 1200 - 16 and p["left"] >= 16


def test_caption_beside_a_tall_target():
    # a full-height side panel: no room above or below -> to its left
    p = _run("m.placeCaption({left:800,top:0,width:400,height:800}, {width:300,height:150}, {width:1200,height:800})")
    assert p["side"] == "left" and p["left"] + 300 <= 800


def test_no_target_centres_the_caption():
    p = _run("m.placeCaption(null, {width:300,height:150}, {width:1200,height:800})")
    assert p["side"] == "center" and p["left"] == 450 and p["top"] == 325
