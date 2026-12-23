"""Ask-bar attachments (frontend/attach.js): chips model + the deterministic
message line. Nothing is auto-sent; a refused path blocks the send."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
node = shutil.which("node")
pytestmark = pytest.mark.skipif(node is None, reason="node not installed")


def _run(body: str):
    js = (f"import {{ createAttachments, attachLine, withAttachments, commit }} from "
          f"{json.dumps((FRONTEND / 'attach.js').as_uri())};\n"
          f"const out = await (async () => {{ {body} }})();\nconsole.log(JSON.stringify(out));")
    r = subprocess.run([node, "--input-type=module", "-e", js], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_chips_dedupe_and_remove():
    out = _run("""
      const a = createAttachments();
      a.add(["/p/one.jpg", "/p/one.jpg", "/p/two.png"], "image");
      a.add(["/p/Trips/"], "folder");
      a.remove("/p/one.jpg");
      return a.list().map((i) => [i.name, i.kind]);
    """)
    assert out == [["two.png", "image"], ["Trips", "folder"]]


def test_message_gets_one_plain_line():
    out = _run("""
      const items = [{ name: "a.jpg", kind: "image" }, { name: "Trips", kind: "folder" }];
      return [attachLine(items), withAttachments("look at these", items), withAttachments("hi", [])];
    """)
    assert out == ["Attached: a.jpg, Trips (folder)", "look at these\n\nAttached: a.jpg, Trips (folder)", "hi"]


def test_commit_registers_each_path_then_returns_text():
    out = _run("""
      const a = createAttachments(); a.add(["/p/x.pdf"], "file"); a.add(["/p/Docs"], "folder");
      const seen = [];
      const text = await commit(a, "summarise", { registerFile: async (p) => { seen.push(p); } });
      return { seen, text };
    """)
    assert out == {"seen": ["/p/x.pdf", "/p/Docs"], "text": "summarise\n\nAttached: x.pdf, Docs (folder)"}


def test_a_refused_path_blocks_the_send_and_is_marked():
    out = _run("""
      const a = createAttachments(); a.add(["/ok.jpg"], "image"); a.add(["/etc/secret"], "file");
      const text = await commit(a, "x", { registerFile: async (p) => { if (p === "/etc/secret") throw { detail: "outside what IO may read" }; } });
      return { text, errs: a.list().map((i) => i.err) };
    """)
    assert out == {"text": None, "errs": ["", "outside what IO may read"]}
