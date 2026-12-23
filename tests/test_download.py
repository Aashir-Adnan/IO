import hashlib

import httpx
import pytest

from io_assistant.download import ChecksumError, download_verified


def _serve(monkeypatch, body):
    t = httpx.MockTransport(lambda req: httpx.Response(200, content=body))
    real = httpx.Client
    monkeypatch.setattr(httpx, "stream",
                        lambda m, u, **kw: real(transport=t).stream(
                            m, u, **{k: v for k, v in kw.items() if k in ("headers",)}))


def test_download_verified_ok_and_progress(tmp_path, monkeypatch):
    body = b"x" * 1000
    _serve(monkeypatch, body)
    seen = []
    dest = tmp_path / "m.bin"
    download_verified("http://h/m.bin", dest, hashlib.sha256(body).hexdigest().upper(),
                      on_chunk=seen.append, chunk=300)
    assert dest.read_bytes() == body and sum(seen) == 1000
    assert not (tmp_path / "m.bin.part").exists()


def test_download_verified_bad_checksum_leaves_nothing(tmp_path, monkeypatch):
    _serve(monkeypatch, b"abc")
    dest = tmp_path / "m.bin"
    with pytest.raises(ChecksumError):
        download_verified("http://h/m.bin", dest, "0" * 64)
    assert list(tmp_path.iterdir()) == []
