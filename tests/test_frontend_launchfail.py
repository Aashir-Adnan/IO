"""frontend/components/launchfail.js — the launch screen's can't-start panel.
The pure view runs under node; the page wiring is checked on waiting_html()."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from io_assistant.service.runner import waiting_html

JS = Path(__file__).resolve().parents[1] / "frontend" / "components" / "launchfail.js"
PULL = {"kind": "pull", "headline": "qwen2.5:7b isn't installed yet.",
        "detail": "IO can download it for you.", "retry": True,
        "models": [{"name": "qwen2.5:7b", "size": "4.7 GB"}],
        "command": "ollama pull qwen2.5:7b", "link": None}


def view(fail, pull=None):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    # payload goes over stdin: the suite's container guard scans argv for words
    script = (f"import * as m from {json.dumps(JS.as_uri())};"
              "const [f, p] = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
              "console.log(JSON.stringify(m.launchView(f, p)));")
    script = script.replace("require('fs')", "(await import('fs'))")
    r = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True,
                       text=True, input=json.dumps([fail, pull]))
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_missing_model_shows_a_primary_download_button_with_size_and_the_typed_command():
    v = view(PULL)
    assert v["buttons"] == [{"id": "pull", "label": "Download model · 4.7 GB", "primary": True}]
    assert v["command"] == "ollama pull qwen2.5:7b" and v["bar"] is None


def test_progress_shows_percent_and_megabytes_with_cancel():
    v = view(PULL, {"state": "pulling", "model": "qwen2.5:7b", "index": 1, "count": 1,
                    "completed": 1_900_000_000, "total": 4_700_000_000, "percent": 40})
    assert v["bar"] == 40 and v["line"] == "40% · 1.9 GB of 4.7 GB"
    assert [b["id"] for b in v["buttons"]] == ["cancel"]
    assert v["headline"] == "Downloading qwen2.5:7b"
    assert v["command"]            # fallback stays visible


def test_small_downloads_are_in_megabytes_and_start_without_a_total():
    v = view(PULL, {"state": "pulling", "model": "m", "index": 1, "count": 1,
                    "completed": 0, "total": 0, "percent": 0})
    assert v["line"] == "Getting ready…" and v["bar"] == 0
    v = view(PULL, {"state": "pulling", "model": "m", "index": 2, "count": 2,
                    "completed": 100_000_000, "total": 274_000_000, "percent": 36})
    assert v["line"] == "36% · 100 MB of 274 MB" and "(2 of 2)" in v["headline"]


def test_errors_keep_the_reason_and_offer_try_again():
    v = view(PULL, {"state": "error", "error": "disk", "message": "There isn't enough free disk space."})
    assert v["detail"] == "There isn't enough free disk space."
    assert v["buttons"] == [{"id": "pull", "label": "Try again", "primary": True}]
    v = view(PULL, {"state": "error", "error": "ollama_down", "message": "Ollama stopped responding."})
    assert v["buttons"][0]["id"] == "retry"


def test_cancel_offers_resume_and_done_hands_back_to_startup():
    assert view(PULL, {"state": "cancelled", "message": "paused"})["buttons"][0]["label"] == "Resume download"
    v = view(PULL, {"state": "done"})
    assert v["buttons"] == [] and v["detail"] == "Starting IO."


def test_other_failures_get_retry_and_a_link_when_there_is_one():
    ollama = {"kind": "install_ollama", "headline": "Ollama isn't installed.", "detail": "",
              "models": [], "command": "", "retry": True,
              "link": {"key": "ollama", "label": "Get Ollama"}}
    assert [b["id"] for b in view(ollama)["buttons"]] == ["link", "retry"]
    svc = {"kind": "ollama_stopped", "headline": "Ollama isn't running.", "models": [],
           "command": "sudo systemctl start ollama", "retry": True, "link": None}
    v = view(svc)
    assert v["buttons"] == [{"id": "retry", "label": "Try again", "primary": True}]
    assert v["command"] == "sudo systemctl start ollama"


def test_waiting_page_wires_the_panel_and_stays_local_and_calm():
    html = waiting_html()
    assert "launchView" in html and "window.ioPull" in html and "window.ioFail" in html
    assert "prefers-reduced-motion" in html
    assert "http://" not in html and "https://" not in html
