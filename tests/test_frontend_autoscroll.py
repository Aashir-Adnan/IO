"""Widget auto-scroll: when content is taller than its card it holds at the
top, creeps down slowly, holds at the bottom, then resets to the top."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


def _run(js: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    mod = json.dumps((FRONTEND / "widgets" / "autoscroll.js").as_uri())
    r = subprocess.run([node, "--input-type=module", "-e",
                        f"import {{ step, HOLD_TOP_MS, HOLD_END_MS, SPEED }} from {mod};{js}"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_no_overflow_never_moves():
    out = _run("let s={phase:'top',t:0,y:0}; for(let i=0;i<500;i++) s=step(s,50,0);"
               "console.log(JSON.stringify(s));")
    assert out["y"] == 0


def test_full_cycle_hold_scroll_hold_reset():
    out = _run("""
      const ov=60; let s={phase:'top',t:0,y:0}; const seen=[];
      const tick=(ms)=>{ for(let i=0;i<ms/50;i++){ s=step(s,50,ov); } seen.push([s.phase, Math.round(s.y)]); };
      tick(HOLD_TOP_MS - 100);             // still holding at the top
      tick(200);                            // started scrolling
      tick(ov / SPEED * 1000 + 200);        // reached the end, holding
      tick(HOLD_END_MS + 100);              // reset to the top
      console.log(JSON.stringify({seen, SPEED}));
    """)
    seen = out["seen"]
    assert seen[0] == ["top", 0]
    assert seen[1][0] == "scroll" and 0 < seen[1][1] < 60
    assert seen[2] == ["end", 60]
    assert seen[3] == ["top", 0]
    assert out["SPEED"] <= 20          # slow: px per second


def test_shrinking_content_clamps():
    out = _run("let s={phase:'scroll',t:0,y:50}; s=step(s,50,10); console.log(JSON.stringify(s));")
    assert out["y"] <= 10
