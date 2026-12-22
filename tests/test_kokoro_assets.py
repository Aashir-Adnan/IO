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


def _assets(tmp_path, url, **kw):
    return ka.KokoroAssets(tmp_path / "k", base_url=url, model_file="onnx/m.onnx", voices=("af_heart",), **kw)


def test_download_verifies_and_reports_progress(server, tmp_path):
    root, url = server
    a = _assets(tmp_path, url, files=_manifest(root))
    assert not a.ready()
    seen = []
    a.download(lambda done, total, name: seen.append((done, total)))
    assert a.ready()
    assert seen[-1] == (5300, 5300) and seen[0][0] <= seen[-1][0]
    assert a.model_path().read_bytes() == b"m" * 5000
    assert a.voice_path("af_heart").exists()
    assert not list((tmp_path / "k").rglob("*.part"))


def test_checksum_mismatch_is_rejected_and_leaves_nothing(server, tmp_path):
    root, url = server
    a = _assets(tmp_path, url, files=_manifest(root, corrupt=True))
    with pytest.raises(SpeakError, match="checksum"):
        a.download(lambda *x: None)
    assert not a.ready()
    assert not list((tmp_path / "k").rglob("*.part"))
    assert not a.model_path().exists()


def test_already_downloaded_files_are_not_fetched_again(server, tmp_path):
    root, url = server
    a = _assets(tmp_path, url, files=_manifest(root))
    a.download(lambda *x: None)
    (root / "onnx" / "m.onnx").unlink()          # server no longer has it
    a.download(lambda *x: None)                  # must not raise
    assert a.ready()


def test_real_manifest_is_pinned_complete_and_small():
    from io_assistant.speak.studio import VOICE_IDS

    assert set(ka.VOICE_HASHES) == set(VOICE_IDS) and len(VOICE_IDS) == 4
    assert all(len(h) == 64 for h in ka.VOICE_HASHES.values())
    assert ka.MODEL_FILE == "onnx/model.onnx"                  # fp32: fp16 emits NaN, int8 is too slow
    assert len(ka.REVISION) == 40                             # a commit, not "main"
    a = ka.KokoroAssets("/nonexistent")
    assert 325e6 < a.total_bytes() < 335e6                    # 325 MB model + four voices, not 28


def test_a_stale_voice_bin_of_the_wrong_size_is_not_ready(server, tmp_path):
    root, url = server
    a = _assets(tmp_path, url, files=_manifest(root))
    a.download(lambda *x: None)
    a.voice_path("af_heart").write_bytes(b"short")
    assert not a.ready()


def test_voice_style_shape(tmp_path):
    a = ka.KokoroAssets(tmp_path / "k", files={}, model_file="x", voices=("af_heart",))
    a.voice_path("af_heart").parent.mkdir(parents=True)
    a.voice_path("af_heart").write_bytes(np.zeros(510 * 256, dtype=np.float32).tobytes())
    assert a.voice_style("af_heart").shape == (510, 1, 256)
    assert np.load(a.voices_npz())["af_heart"].shape == (510, 1, 256)
