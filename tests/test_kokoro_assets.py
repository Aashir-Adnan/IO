"""Kokoro's first-use download: pinned URLs, checksum verification, progress.
Served from a local HTTP server — no real download in the default run."""
import hashlib
import http.server
import threading

import numpy as np
import pytest

from io_assistant.speak import kokoro_assets as ka
from io_assistant.speak.interface import SpeakError


@pytest.fixture
def server(tmp_path):
    root = tmp_path / "srv"
    root.mkdir()
    handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=str(root), **k)  # noqa: E731
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield root, f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


def _manifest(root, corrupt=False):
    files = {}
    for name, body in {"onnx/m.onnx": b"m" * 5000, "voices/af_heart.bin": b"v" * 300}.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body)
        files[name] = ka.Asset(name, "bad" * 21 + "x" if corrupt else hashlib.sha256(body).hexdigest(), len(body))
    return files


def test_download_verifies_and_reports_progress(server, tmp_path):
    root, url = server
    a = ka.KokoroAssets(tmp_path / "k", base_url=url, files=_manifest(root), model_files={"fp16": "onnx/m.onnx"},
                        voices=("af_heart",))
    assert not a.ready("fp16")
    seen = []
    a.download("fp16", lambda done, total, name: seen.append((done, total)))
    assert a.ready("fp16")
    assert seen[-1] == (5300, 5300) and seen[0][0] <= seen[-1][0]
    assert a.model_path("fp16").read_bytes() == b"m" * 5000
    assert a.voice_path("af_heart").exists()
    assert not list((tmp_path / "k").rglob("*.part"))


def test_checksum_mismatch_is_rejected_and_leaves_nothing(server, tmp_path):
    root, url = server
    a = ka.KokoroAssets(tmp_path / "k", base_url=url, files=_manifest(root, corrupt=True),
                        model_files={"fp16": "onnx/m.onnx"}, voices=("af_heart",))
    with pytest.raises(SpeakError, match="checksum"):
        a.download("fp16", lambda *x: None)
    assert not a.ready("fp16")
    assert not list((tmp_path / "k").rglob("*.part"))
    assert not a.model_path("fp16").exists()


def test_already_downloaded_files_are_not_fetched_again(server, tmp_path):
    root, url = server
    a = ka.KokoroAssets(tmp_path / "k", base_url=url, files=_manifest(root),
                        model_files={"fp16": "onnx/m.onnx"}, voices=("af_heart",))
    a.download("fp16", lambda *x: None)
    (root / "onnx" / "m.onnx").unlink()          # server no longer has it
    a.download("fp16", lambda *x: None)          # must not raise
    assert a.ready("fp16")


def test_real_manifest_is_pinned_and_complete():
    from io_assistant.speak.studio import KOKORO_VOICES

    assert set(ka.VOICE_HASHES) == set(KOKORO_VOICES)
    assert all(len(h) == 64 for h in ka.VOICE_HASHES.values())
    assert set(ka.MODEL_FILES) == {"fp16", "int8"}
    assert len(ka.REVISION) == 40                # a commit, not "main"


def test_voices_npz_is_built_from_the_bins(server, tmp_path):
    a = ka.KokoroAssets(tmp_path / "k", files={}, model_files={}, voices=("af_heart",))
    a.voice_path("af_heart").parent.mkdir(parents=True)
    a.voice_path("af_heart").write_bytes(np.zeros(510 * 256, dtype=np.float32).tobytes())
    npz = a.voices_npz()
    assert np.load(npz)["af_heart"].shape == (510, 1, 256)
    assert a.voice_style("af_heart").shape == (510, 1, 256)
