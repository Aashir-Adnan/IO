import hashlib
import json
import runpy
from pathlib import Path

import pytest

from io_assistant.updates import release as rel

SCRIPT = Path(__file__).resolve().parents[1] / "packaging" / "make_manifest.py"


@pytest.fixture
def mm():
    return runpy.run_path(str(SCRIPT))


def _files(d: Path) -> dict[str, bytes]:
    files = {
        "IO-0.2.0-linux-x86_64.run": b"run",
        "IO-0.2.0-linux-x86_64.tar.gz": b"tgz",
        "IO-0.2.0-windows-x64-setup.exe": b"exe",
        "IO-0.2.0-linux-x86_64.sha256": b"ignored",
    }
    for n, b in files.items():
        (d / n).write_bytes(b)
    return files


def test_manifest_points_each_platform_at_its_installer(mm, tmp_path):
    files = _files(tmp_path)
    m = mm["build_manifest"](tmp_path, "v0.2.0", "owner/IO")
    assert m["version"] == "0.2.0" and m["tag"] == "v0.2.0"
    lin, win = m["assets"]["linux-x86_64"], m["assets"]["windows-x64"]
    assert lin["name"] == "IO-0.2.0-linux-x86_64.run"     # the .run, not the tarball
    assert win["name"] == "IO-0.2.0-windows-x64-setup.exe"
    assert lin["url"] == ("https://github.com/owner/IO/releases/download/v0.2.0/"
                          "IO-0.2.0-linux-x86_64.run")
    assert lin["sha256"] == hashlib.sha256(files[lin["name"]]).hexdigest()
    assert lin["size"] == 3
    assert m["notes_url"] == "https://github.com/owner/IO/releases/tag/v0.2.0"


def test_sha256sums_lists_every_artifact(mm, tmp_path):
    _files(tmp_path)
    sums = mm["sha256sums"](tmp_path)
    names = [line.split("  ")[1] for line in sums.strip().splitlines()]
    assert names == sorted(["IO-0.2.0-linux-x86_64.run", "IO-0.2.0-linux-x86_64.tar.gz",
                            "IO-0.2.0-windows-x64-setup.exe"])


def test_manifest_round_trips_through_the_updater(mm, tmp_path):
    _files(tmp_path)
    m = json.loads(json.dumps(mm["build_manifest"](tmp_path, "v0.2.0", "o/r")))
    assert rel.is_newer(m["version"], "0.1.0")
    assert set(m["assets"]["linux-x86_64"]) >= {"name", "url", "sha256", "size"}
