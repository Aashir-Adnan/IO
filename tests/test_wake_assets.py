"""The one-time confirm-model download (pinned, checksummed) and the confirm step."""
import hashlib
import http.server
import threading

import numpy as np
import pytest

from io_assistant.wake import assets as A
from io_assistant.wake.verify import WhisperVerifier


@pytest.fixture
def server(tmp_path):
    root = tmp_path / "srv"
    root.mkdir()
    body = {"a.bin": b"alpha" * 100, "b.txt": b"beta" * 10}
    for n, b in body.items():
        (root / n).write_bytes(b)

    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(root), **k)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", body, root
    srv.shutdown()


def _files(body, bad=None):
    return tuple(A.Asset(n, hashlib.sha256((b"x" if n == bad else b)).hexdigest(), len(b)) for n, b in body.items())


def test_download_verifies_and_is_idempotent(server, tmp_path):
    url, body, _ = server
    m = A.ConfirmModel(tmp_path / "m", base_url=url, files=_files(body))
    assert not m.ready() and m.total_bytes() == sum(len(b) for b in body.values())
    seen = []
    m.download(lambda d, t: seen.append((d, t)))
    assert m.ready() and seen[-1][0] == seen[-1][1] and m.total_bytes() == 0
    m.download()                                           # nothing left: no request needed


def test_a_corrupt_download_is_refused_and_leaves_nothing(server, tmp_path):
    url, body, _ = server
    m = A.ConfirmModel(tmp_path / "m", base_url=url, files=_files(body, bad="b.txt"))
    with pytest.raises(A.ConfirmModelError):
        m.download()
    assert not m.ready() and not (m.dir / "b.txt").exists() and not list(m.dir.glob("*.part"))


def test_pinned_revision_and_four_files():
    assert len(A.REVISION) == 40 and A.REVISION in A.BASE_URL
    assert {f.name for f in A.FILES} == {"config.json", "tokenizer.json", "vocabulary.txt", "model.bin"}
    assert all(len(f.sha256) == 64 for f in A.FILES)


def test_confirm_uses_the_transcript_and_survives_a_broken_model(tmp_path, monkeypatch):
    v = WhisperVerifier(A.ConfirmModel(tmp_path))
    audio = np.zeros(100, np.int16)
    monkeypatch.setattr(v, "transcribe", lambda s: "Hey IO.")
    assert v.confirm(audio)
    monkeypatch.setattr(v, "transcribe", lambda s: "Hey IO. Gentlemen.")
    assert not v.confirm(audio)

    def boom(_):
        raise RuntimeError("model missing")
    monkeypatch.setattr(v, "transcribe", boom)
    assert not v.confirm(audio)
