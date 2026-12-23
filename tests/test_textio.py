"""Content-based text detection and encoding / line-ending round trips."""
from __future__ import annotations

import pytest

from io_assistant.files.textio import decode_text, detect, encode_text, sniff_is_text


@pytest.mark.parametrize("name,raw", [
    ("a.py", b"print('hi')\n"),
    ("Dockerfile", b"FROM python:3.12\nRUN echo hi\n"),
    (".env", b"KEY=value\nOTHER=2\n"),
    ("noext", b"just words\n"),
    ("weird.xyz123", "naïve café\n".encode()),
    ("data.csv", b"a,b\n1,2\n"),
    ("empty", b""),
])
def test_text_by_content_not_extension(name, raw):
    assert sniff_is_text(raw)


@pytest.mark.parametrize("raw", [
    b"\x89PNG\r\n\x1a\n" + b"\x00" * 50,
    b"%PDF-1.7\n" + bytes(range(0, 255)) * 4,
    b"PK\x03\x04" + b"\x00" * 30,
    bytes(range(256)) * 8,
    b"MZ\x90\x00" + b"\x00\x01\x02" * 400,
])
def test_binary_by_content(raw):
    assert not sniff_is_text(raw)


def test_utf8_roundtrip_lf():
    raw = "héllo\nwörld\n".encode()
    info = detect(raw)
    assert (info.encoding, info.newline, info.bom) == ("utf-8", "lf", False)
    text = decode_text(raw, info)
    assert text == "héllo\nwörld\n"
    assert encode_text(text, info) == raw


def test_utf8_bom_is_kept():
    raw = b"\xef\xbb\xbfhello\n"
    info = detect(raw)
    assert info.bom and info.encoding == "utf-8"
    assert decode_text(raw, info) == "hello\n"
    assert encode_text("hello\nmore\n", info) == b"\xef\xbb\xbfhello\nmore\n"


@pytest.mark.parametrize("enc,bom", [("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff")])
def test_utf16_with_bom_roundtrips(enc, bom):
    raw = bom + "line one\r\nline two\r\n".encode(enc)
    assert sniff_is_text(raw)
    info = detect(raw)
    assert info.encoding == enc and info.newline == "crlf"
    text = decode_text(raw, info)
    assert text == "line one\nline two\n"            # normalised for the model
    assert encode_text(text, info) == raw


def test_crlf_is_normalised_for_the_model_and_restored():
    raw = b"a\r\nb\r\nc\r\n"
    info = detect(raw)
    assert info.newline == "crlf"
    assert decode_text(raw, info) == "a\nb\nc\n"
    assert encode_text("a\nb\nX\n", info) == b"a\r\nb\r\nX\r\n"


def test_mixed_endings_roundtrip_unchanged_when_untouched():
    raw = b"a\r\nb\nc\r\n"
    info = detect(raw)
    assert info.newline == "mixed"
    assert encode_text(decode_text(raw, info), info) == raw


def test_latin1_fallback_roundtrips_bytes():
    raw = b"caf\xe9 cr\xe8me\n"                       # not valid UTF-8
    assert sniff_is_text(raw)
    info = detect(raw)
    assert info.encoding == "latin-1"
    text = decode_text(raw, info)
    assert text == "café crème\n"
    assert encode_text(text, info) == raw


def test_latin1_file_gets_utf8_when_new_text_does_not_fit():
    info = detect(b"caf\xe9\n")
    out = encode_text("café ✓\n", info)                # ✓ not in latin-1
    assert out == "café ✓\n".encode("utf-8")
