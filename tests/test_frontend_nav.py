"""Navigation model (frontend/nav.js): Back always goes up exactly one level —
first out of a drill-down (a Galaxy planet, a member), then to the view the user
came from, never past Home, never in a loop."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
node = shutil.which("node")
pytestmark = pytest.mark.skipif(node is None, reason="node not installed")


def _run(body: str):
    js = (f"import {{ createNav, VIEW_TITLES }} from {json.dumps((FRONTEND / 'nav.js').as_uri())};\n"
          f"const out = (() => {{ {body} }})();\nconsole.log(JSON.stringify(out));")
    r = subprocess.run([node, "--input-type=module", "-e", js], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_back_returns_to_the_view_you_came_from():
    out = _run("""
      const n = createNav();
      n.go("library"); n.go("records");
      const a = n.back(), v1 = n.view;
      const b = n.back(), v2 = n.view;
      const c = n.back();
      return { a, v1, b, v2, c, still: n.view };
    """)
    assert out == {"a": "view", "v1": "library", "b": "view", "v2": "standby", "c": None, "still": "standby"}


def test_back_leaves_drill_downs_before_the_view():
    out = _run("""
      const n = createNav(), calls = [];
      n.go("galaxy");
      n.setLevels([{ id: "p", label: "Family", back: () => { calls.push("planet"); n.setLevels([]); } }]);
      const first = n.back();
      const second = n.back();
      return { first, second, calls, view: n.view, levels: n.levels.length };
    """)
    assert out == {"first": "level", "second": "view", "calls": ["planet"], "view": "standby", "levels": 0}


def test_member_level_unwinds_one_step_at_a_time():
    out = _run("""
      const n = createNav(), seen = [];
      n.go("galaxy");
      const lv = (id, label) => ({ id, label, back: () => seen.push(id) });
      n.setLevels([lv("planet", "Friends"), lv("member", "Maya")]);
      n.back();                       // the handler would re-sync levels; emulate it
      n.setLevels([lv("planet", "Friends")]);
      n.back();
      return { seen, left: n.levels.length };
    """)
    assert out == {"seen": ["member", "planet"], "left": 0}


def test_revisiting_a_view_truncates_instead_of_growing_a_loop():
    out = _run("""
      const n = createNav();
      n.go("records"); n.go("galaxy"); n.go("records"); n.go("galaxy");
      const depth = n.depth;
      n.back();
      return { depth, view: n.view };
    """)
    assert out == {"depth": 3, "view": "records"}


def test_home_resets_history_and_same_view_is_a_noop():
    out = _run("""
      const n = createNav();
      n.go("library"); const same = n.go("library");
      n.go("galaxy"); n.go("standby");
      return { same, depth: n.depth, can: n.canBack() };
    """)
    assert out == {"same": False, "depth": 1, "can": False}


def test_back_label_names_the_destination_and_crumbs_the_trail():
    out = _run("""
      const n = createNav();
      n.go("library"); n.go("galaxy");
      const l1 = n.backLabel();
      n.setLevels([{ id: "p", label: "Friends", back() {} }]);
      return { l1, l2: n.backLabel(), crumbs: n.crumbs().map((c) => c.label) };
    """)
    assert out == {"l1": "Library", "l2": "Galaxy", "crumbs": ["Galaxy", "Friends"]}


def test_changing_view_clears_levels():
    out = _run("""
      const n = createNav();
      n.go("galaxy"); n.setLevels([{ id: "p", label: "Friends", back() {} }]);
      n.go("records");
      return { levels: n.levels.length };
    """)
    assert out == {"levels": 0}


def test_jump_to_a_crumb_unwinds_to_it():
    out = _run("""
      const n = createNav(), seen = [];
      n.go("galaxy");
      let lv = [];
      const mk = (id) => ({ id, label: id, back: () => { seen.push(id); lv.pop(); n.setLevels(lv.slice()); } });
      lv = [mk("planet"), mk("member")]; n.setLevels(lv.slice());
      n.jump(1);                      // crumbs: Galaxy(0) planet(1) member(2) → planet
      return { seen, left: n.levels.map((l) => l.id) };
    """)
    assert out == {"seen": ["member"], "left": ["planet"]}
