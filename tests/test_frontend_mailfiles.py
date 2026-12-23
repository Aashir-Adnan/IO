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
    script = (f"import {{ fileSize, mailFileIcon }} from {json.dumps((FRONTEND / 'components/card.js').as_uri())};"
              f"console.log(JSON.stringify({expr}));")
    r = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_file_size_labels():
    assert _node('[fileSize(0), fileSize(900), fileSize(1536), fileSize(5*1048576)]') == ["", "900 B", "1.5 KB", "5.0 MB"]


def test_icon_by_type():
    assert _node('[mailFileIcon("a.png",""), mailFileIcon("x","image/jpeg"), mailFileIcon("n.txt",""), '
                 'mailFileIcon("a.pdf","application/pdf")]') == ["image", "image", "fileText", "file"]


def test_icons_for_attachment_chips_exist():
    import re
    src = (FRONTEND / "vendor/icons.js").read_text()
    for name in ("download", "warning", "check", "file", "fileText", "image"):
        assert re.search(rf"^\s+{name}:", src, re.M), name
