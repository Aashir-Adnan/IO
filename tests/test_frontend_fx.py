"""Shared micro-interactions (frontend/fx.js): hold-to-confirm timing and cancel, delete-collapse
then removal, odometer shape. Pure parts run under node with tiny fake elements."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
node = shutil.which("node")
pytestmark = pytest.mark.skipif(node is None, reason="node not installed")


def _run(body: str):
    js = (f"import {{ holdToConfirm, collapse, roll, checkSvg, skeleton }} from {json.dumps((FRONTEND / 'fx.js').as_uri())};\n"
          "const sleep = (ms) => new Promise((r) => setTimeout(r, ms));\n"
          "const fake = () => { const L = {}, c = new Set(); return { L, c, style: { setProperty() {} },\n"
          "  classList: { add: (x) => c.add(x), remove: (x) => c.delete(x) },\n"
          "  addEventListener: (e, f) => (L[e] ||= []).push(f), fire: (e, o = {}) => (L[e] || []).forEach((f) => f({ button: 0, preventDefault() {}, ...o })) }; };\n"
          f"const out = await (async () => {{ {body} }})();\nconsole.log(JSON.stringify(out));")
    r = subprocess.run([node, "--input-type=module", "-e", js], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_hold_confirms_only_after_the_full_hold():
    out = _run("""
      const el = fake(); let n = 0;
      holdToConfirm(el, () => n++, { ms: 40 });
      el.fire("pointerdown"); const mid = el.c.has("holding");
      await sleep(15); el.fire("pointerup"); await sleep(50);      // released early
      const early = n, cleared = !el.c.has("holding");
      el.fire("pointerdown"); await sleep(70);                      // held through
      el.fire("pointerup");
      return { mid, early, cleared, n, after: el.c.has("holding") };
    """)
    assert out == {"mid": True, "early": 0, "cleared": True, "n": 1, "after": False}


def test_hold_by_keyboard_runs_once_and_leaving_cancels():
    out = _run("""
      const el = fake(); let n = 0;
      holdToConfirm(el, () => n++, { ms: 30 });
      el.fire("keydown", { key: " " }); el.fire("keydown", { key: " " });   // auto-repeat must not restart
      await sleep(60); const kb = n;
      el.fire("pointerdown"); el.fire("pointerleave"); await sleep(50);
      return { kb, n };
    """)
    assert out == {"kb": 1, "n": 1}


def test_collapse_removes_the_row_then_runs_after():
    out = _run("""
      const log = [], kids = [];
      const parent = { children: kids };
      const el = { parentElement: parent, getBoundingClientRect: () => ({ top: 0, bottom: 10, left: 0 }), remove: () => log.push("removed") };
      globalThis.innerHeight = 800;
      await collapse(el, () => log.push("after"));
      return log;
    """)
    assert out == ["removed", "after"]


def test_roll_keeps_digit_columns_and_rebuilds_on_shape_change():
    out = _run("""
      const el = { dataset: {}, children: [], setAttribute() {}, innerHTML: "" };
      roll(el, "12");  const a = (el.innerHTML.match(/class="dg"/g) || []).length;
      el.innerHTML = "kept"; roll(el, "34");                           // same shape: no rebuild
      const same = el.innerHTML;
      roll(el, "3/40"); const b = (el.innerHTML.match(/class="dg"/g) || []).length;
      return { a, same, b, svg: checkSvg(16).includes("pathLength"), sk: (skeleton(3).match(/class="skel /g) || []).length };
    """)
    assert out == {"a": 2, "same": "kept", "b": 3, "svg": True, "sk": 3}
