"""frontend/motion.js — the Kinetic-type motion layer. The pure helpers run
under node; DOM behaviour is checked in the window (see knowledge/desktop-app.md)."""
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
        f"import * as m from {json.dumps((FRONTEND / 'motion.js').as_uri())};"
        f"console.log(JSON.stringify({expr}));"
    )
    r = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_spring_is_a_linear_easing_that_settles_at_one():
    s = _run("m.spring({ stiffness: 210, damping: 21 })")
    assert s["easing"].startswith("linear(0, ") and s["easing"].endswith(", 1)")
    assert 300 < s["duration"] < 1500


def test_stagger_delays_are_capped():
    assert _run("m.staggerDelays(5, { step: 30 })") == [0, 30, 60, 90, 120]
    # past the cap, the rest start together so long lists never drag
    assert _run("m.staggerDelays(12, { step: 30, cap: 3, delay: 100 })") == \
        [100, 130, 160, 190] + [190] * 8


def test_reduced_frames_keep_only_opacity():
    frames = _run('m.reduceFrames([{ transform: "translateY(22px)", opacity: 0 }, { transform: "none", opacity: 1 }])')
    assert frames == [{"opacity": 0}, {"opacity": 1}]
    # no opacity at all → a no-op pair, never a spatial move
    assert _run('m.reduceFrames([{ transform: "scale(.9)" }, { transform: "none" }])') == \
        [{"opacity": 1}, {"opacity": 1}]


def test_letter_spans_escape_text_and_index_letters():
    html = _run('m.letterSpans("a<b> & c")')
    assert "<b>" not in html.replace('<b class="k-l"', "")   # the user's "<b>" is escaped
    # one span per character, so the escaped "<b>" is split across spans
    assert ">&lt;</b>" in html and ">&gt;</b>" in html and ">&amp;</b>" in html
    assert html.count('class="k-l"') == len("a<b> & c")
    assert 'style="--i:0"' in html and "&nbsp;" in html


def test_js_durations_mirror_the_css_tokens():
    """One duration scale: motion.js DUR == --dur-* in tokens.css."""
    import re
    css = (FRONTEND / "tokens.css").read_text()
    tokens = {k: int(v) for k, v in re.findall(r"--dur-(fast|base|slow):\s*(\d+)ms", css)}
    assert tokens == _run("m.DUR")


def test_no_hardcoded_easing_curves_in_css():
    """Easing curves live in tokens.css only."""
    for name in ("app.css", "motion.css"):
        assert "cubic-bezier" not in (FRONTEND / name).read_text(), name
