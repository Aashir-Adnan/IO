"""Guards for the release installers (packaging/): they are shell/PowerShell,
so check what can drift from the Python side without running them."""
import shutil
import subprocess
from pathlib import Path

import pytest

from io_assistant.config import PROFILE_DEFAULTS

ROOT = Path(__file__).resolve().parents[1]
LINUX = ROOT / "packaging" / "linux"
BASH = shutil.which("bash")


@pytest.mark.skipif(BASH is None, reason="bash not installed")
@pytest.mark.parametrize("script", ["build.sh", "install.sh", "uninstall.sh", "run-header.sh"])
def test_linux_scripts_parse(script):
    r = subprocess.run([BASH, "-n", str(LINUX / script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_payload_paths_exist():
    paths = [line.strip() for line in (ROOT / "packaging" / "payload.txt").read_text().splitlines()
             if line.strip() and not line.strip().startswith("#")]
    assert "io_assistant" in paths and "uv.lock" in paths
    assert [p for p in paths if not (ROOT / p).exists()] == []


@pytest.mark.skipif(BASH is None, reason="bash not installed")
def test_install_sh_reads_the_real_default_model():
    """install.sh scrapes the light model out of config.py (it runs before the
    venv exists); keep that scrape working."""
    line = next(l for l in (LINUX / "install.sh").read_text().splitlines()
                if l.startswith("MODEL=$(sed"))
    cmd = line.removeprefix("MODEL=$(").removesuffix(")").replace('"$FROM/', f'"{ROOT}/')
    r = subprocess.run([BASH, "-c", cmd], capture_output=True, text=True)
    assert r.stdout.strip() == PROFILE_DEFAULTS["light"]["instruct_model"]


def test_inno_script_references_shipped_files():
    iss = (ROOT / "packaging" / "windows" / "io.iss").read_text()
    assert "InfoBeforeFile=downloads.txt" in iss
    assert (ROOT / "packaging" / "windows" / "downloads.txt").exists()
    assert "setup-deps.ps1" in iss and "PrivilegesRequired=lowest" in iss
    stage = (ROOT / "packaging" / "windows" / "stage.ps1").read_text()
    assert "setup-deps.ps1" in stage and "payload.txt" in stage


def test_windows_scripts_are_ascii():
    """Windows PowerShell 5.1 reads BOM-less scripts as ANSI: keep them ASCII."""
    for p in (ROOT / "packaging" / "windows").iterdir():
        assert p.read_bytes().isascii(), p.name


def test_inno_code_has_no_line_starting_with_a_char_literal():
    """ISPP reads a line that starts with `#` as a preprocessor directive, so
    `#13#10` must never begin a line (broke the v0.1.0-rc1 build)."""
    import re

    iss = (ROOT / "packaging" / "windows" / "io.iss").read_text().splitlines()
    assert [l for l in iss if re.match(r"\s*#\d", l)] == []


def test_installers_offer_the_kokoro_voice_not_piper():
    for rel in ("windows/downloads.txt", "windows/setup-deps.ps1", "linux/install.sh"):
        text = (ROOT / "packaging" / rel).read_text()
        assert "piper" not in text.lower(), rel
        assert "Kokoro" in text and "--fetch-voice" in text or rel.endswith("downloads.txt"), rel
    dl = (ROOT / "packaging" / "windows" / "downloads.txt").read_text()
    assert "~330 MB" in dl and "Kokoro" in dl
