import hashlib
import http.server
import threading

import pytest

from io_assistant.faces.assets import MODELS, REVISION, Asset, FaceModelError, FaceModels


def test_pinned_revision_and_checksums_are_well_formed():
    assert len(REVISION) == 40
    for a in MODELS.values():
        assert len(a.sha256) == 64 and a.size > 0 and a.name.endswith(".onnx")


@pytest.fixture
def server(tmp_path):
    root = tmp_path / "srv"
    (root / "m").mkdir(parents=True)
    (root / "m" / "det.onnx").write_bytes(b"detector-bytes")
    (root / "m" / "rec.onnx").write_bytes(b"recognizer-bytes" * 100)

    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(root), **k)
        def log_message(self, *a): pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", root
    srv.shutdown()


def _assets(root, bad=False):
    def a(name, path):
        data = (root / path).read_bytes()
        return Asset(name, path, hashlib.sha256(data + (b"!" if bad else b"")).hexdigest(), len(data))
    return {"detector": a("det.onnx", "m/det.onnx"), "recognizer": a("rec.onnx", "m/rec.onnx")}


def test_download_verifies_and_reports_progress(server, tmp_path):
    url, root = server
    fm = FaceModels(tmp_path / "models", base_url=url, assets=_assets(root))
    assert not fm.ready() and fm.total_bytes() == 14 + 1600
    seen = []
    fm.download(lambda d, t: seen.append((d, t)))
    assert fm.ready() and seen[0][0] == 0 and seen[-1] == (1614, 1614)
    assert not list((tmp_path / "models").glob("*.part"))
    fm.download()                                    # already there: nothing fetched
    assert fm.total_bytes() == 0


def test_checksum_mismatch_is_refused_and_nothing_kept(server, tmp_path):
    url, root = server
    fm = FaceModels(tmp_path / "models", base_url=url, assets=_assets(root, bad=True))
    with pytest.raises(FaceModelError, match="checksum"):
        fm.download()
    assert not fm.ready() and not list((tmp_path / "models").glob("*"))


def test_http_error_is_a_clear_error(server, tmp_path):
    url, root = server
    assets = _assets(root)
    assets["detector"] = Asset("det.onnx", "m/missing.onnx", "0" * 64, 5)
    with pytest.raises(FaceModelError, match="download failed"):
        FaceModels(tmp_path / "models", base_url=url, assets=assets).download()
