"""The Drive client against a real local fake Drive server (tests/fake_drive.py)."""
import pytest

from tests.fake_drive import FOLDER, GDOC, GSHEET, GSLIDES, FakeDrive
from io_assistant.drive.client import DriveClient, DriveError, TokenSource, esc_q


@pytest.fixture()
def drive():
    d = FakeDrive()
    yield d
    d.close()


def make(drive, **kw):
    ts = TokenSource("rt-good", "cid", "csecret", token_uri=drive.token_uri)
    kw.setdefault("sleep", lambda s: None)
    return DriveClient(ts, api=drive.base, **kw)


def test_esc_q_escapes_quotes_and_backslashes():
    assert esc_q("Dan's \\ file") == "Dan\\'s \\\\ file"


def test_list_folder_folders_first_and_paged(drive):
    drive.folder("Work", id="w1")
    for i in range(5):
        drive.add(f"f{i}.txt", b"x", parents=("w1",))
    drive.add("outside.txt")
    c = make(drive)
    got = c.list_folder("w1", limit=100, page_size=2)       # 3 pages
    assert [f.name for f in got] == [f"f{i}.txt" for i in range(5)]
    assert all(not f.is_folder for f in got)
    root = c.list_folder("root")
    assert [f.name for f in root] == ["Work", "outside.txt"]
    assert root[0].is_folder and not root[1].is_folder
    assert root[1].size == 0


def test_list_hides_trashed_and_respects_limit(drive):
    drive.add("gone.txt", b"x", trashed=True)
    for i in range(4):
        drive.add(f"a{i}.txt", b"x")
    c = make(drive)
    assert [f.name for f in c.list_folder("root", limit=3)] == ["a0.txt", "a1.txt", "a2.txt"]


def test_search_by_name_is_case_insensitive_and_quote_safe(drive):
    drive.add("Dan's Invoice.pdf", b"x")
    drive.add("notes.txt", b"y")
    c = make(drive)
    assert [f.name for f in c.search("invoice")] == ["Dan's Invoice.pdf"]
    assert [f.name for f in c.search("dan's")] == ["Dan's Invoice.pdf"]
    assert c.search("zzz") == []


def test_search_within_a_folder(drive):
    drive.folder("Work", id="w1")
    drive.add("plan.txt", b"x", parents=("w1",))
    drive.add("plan2.txt", b"x")
    c = make(drive)
    assert [f.name for f in c.search("plan", folder_id="w1")] == ["plan.txt"]


def test_find_folder_path_walks_segments(drive):
    drive.folder("Work", id="w1")
    drive.folder("Invoices", parents=("w1",), id="i1")
    drive.folder("Invoices", id="i-other")           # same name elsewhere
    c = make(drive)
    assert c.find_folder("Work/invoices").id == "i1"
    assert c.find_folder("work").id == "w1"
    assert c.find_folder("Nope") is None
    assert c.find_folder("Work/Nope") is None
    assert c.find_folder("") .id == "root"


def test_download_binary_file(drive, tmp_path):
    f = drive.add("report.pdf", b"%PDF-bytes", mime="application/pdf")
    c = make(drive)
    seen = []
    p = c.download(c.get(f["id"]), tmp_path, progress=lambda done, total: seen.append((done, total)))
    assert p == tmp_path / "report.pdf" and p.read_bytes() == b"%PDF-bytes"
    assert seen and seen[-1] == (10, 10)
    assert not list(tmp_path.glob("*.part"))


def test_download_never_overwrites(drive, tmp_path):
    f = drive.add("a.txt", b"new")
    (tmp_path / "a.txt").write_bytes(b"mine")
    c = make(drive)
    p = c.download(c.get(f["id"]), tmp_path)
    assert (tmp_path / "a.txt").read_bytes() == b"mine"
    assert p.name == "a (2).txt" and p.read_bytes() == b"new"
    assert c.download(c.get(f["id"]), tmp_path).name == "a (3).txt"


def test_download_sanitises_remote_name(drive, tmp_path):
    f = drive.add("../../evil.sh", b"x")
    c = make(drive)
    p = c.download(c.get(f["id"]), tmp_path)
    assert p.parent == tmp_path and "/" not in p.name and p.name != ""


@pytest.mark.parametrize("mime,ext,export", [
    (GDOC, ".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    (GSHEET, ".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    (GSLIDES, ".pdf", "application/pdf"),
])
def test_google_files_are_exported_to_a_sensible_format(drive, tmp_path, mime, ext, export):
    f = drive.add("Plan", b"", mime=mime)
    c = make(drive)
    p = c.download(c.get(f["id"]), tmp_path)
    assert p.name == "Plan" + ext
    assert p.read_bytes().startswith(f"EXPORT:{export}".encode())


def test_export_format_override_and_unknown(drive, tmp_path):
    f = drive.add("Plan", b"", mime=GDOC)
    c = make(drive)
    p = c.download(c.get(f["id"]), tmp_path, export="pdf")
    assert p.name == "Plan.pdf"
    p = c.download(c.get(f["id"]), tmp_path, export="txt")
    assert p.name == "Plan.txt"
    with pytest.raises(DriveError) as e:
        c.download(c.get(f["id"]), tmp_path, export="mp3")
    assert e.value.kind == "bad_request"


def test_export_too_large_is_a_clear_message(drive, tmp_path):
    f = drive.add("Big", b"", mime=GDOC)
    drive.fail_next("/export", 403, "exportSizeLimitExceeded")
    c = make(drive)
    with pytest.raises(DriveError) as e:
        c.download(c.get(f["id"]), tmp_path)
    assert e.value.kind == "too_big" and "10 MB" in e.value.message


def test_download_size_cap(drive, tmp_path):
    f = drive.add("huge.bin", b"x" * 5000)
    c = make(drive)
    with pytest.raises(DriveError) as e:
        c.download(c.get(f["id"]), tmp_path, max_bytes=1000)
    assert e.value.kind == "too_big"
    assert not list(tmp_path.iterdir())


def test_download_folder_is_refused(drive, tmp_path):
    drive.folder("Work", id="w1")
    c = make(drive)
    with pytest.raises(DriveError) as e:
        c.download(c.get("w1"), tmp_path)
    assert e.value.kind == "bad_request" and "folder" in e.value.message


def test_not_found(drive):
    c = make(drive)
    with pytest.raises(DriveError) as e:
        c.get("nope")
    assert e.value.kind == "not_found"


# ---- upload ---------------------------------------------------------------
def test_upload_small_file_multipart(drive, tmp_path):
    src = tmp_path / "hello.txt"
    src.write_bytes(b"hello drive")
    c = make(drive)
    seen = []
    up = c.upload_file(src, "root", progress=lambda d, t: seen.append((d, t)))
    assert up.name == "hello.txt"
    assert drive.named("hello.txt")[0]["_content"] == b"hello drive"
    assert seen[-1] == (11, 11)
    assert any("uploadType=multipart" in p for _, p in drive.requests)


def test_upload_large_file_resumable_in_chunks(drive, tmp_path):
    data = bytes(range(256)) * 3000                 # 768000 bytes
    src = tmp_path / "big.bin"
    src.write_bytes(data)
    c = make(drive, chunk_size=256 * 1024, multipart_max=1024)
    seen = []
    up = c.upload_file(src, "root", progress=lambda d, t: seen.append(d))
    assert drive.files[up.id]["_content"] == data
    assert len(drive.chunk_log) == 3 and drive.chunk_log[0].startswith("bytes 0-262143/768000")
    assert seen == sorted(seen) and seen[-1] == len(data)


def test_resumable_survives_a_server_error_mid_upload(drive, tmp_path):
    data = b"z" * 600_000
    src = tmp_path / "big.bin"
    src.write_bytes(data)
    drive.fail_next("/upload/session/", 503, "backendError", times=1)
    c = make(drive, chunk_size=256 * 1024, multipart_max=1024)
    up = c.upload_file(src, "root")
    assert drive.files[up.id]["_content"] == data
    assert any(cr.startswith("bytes */") for cr in drive.chunk_log)


def test_upload_never_overwrites_it_renames(drive, tmp_path):
    drive.add("hello.txt", b"old")
    src = tmp_path / "hello.txt"
    src.write_bytes(b"new")
    c = make(drive)
    up = c.upload_file(src, "root")
    assert up.name == "hello (2).txt"
    assert [f["_content"] for f in drive.named("hello.txt")] == [b"old"]
    assert drive.named("hello (2).txt")[0]["_content"] == b"new"
    assert c.upload_file(src, "root").name == "hello (3).txt"


def test_upload_size_cap_and_missing(drive, tmp_path):
    src = tmp_path / "x.bin"
    src.write_bytes(b"x" * 100)
    c = make(drive)
    with pytest.raises(DriveError) as e:
        c.upload_file(src, "root", max_bytes=10)
    assert e.value.kind == "too_big"
    with pytest.raises(DriveError) as e:
        c.upload_file(tmp_path / "missing.txt", "root")
    assert e.value.kind == "bad_request"
    assert all("upload" not in p for _, p in drive.requests)


def test_ensure_folder_reuses_or_creates(drive):
    c = make(drive)
    a = c.ensure_folder("IO uploads", "root")
    b = c.ensure_folder("IO uploads", "root")
    assert a.id == b.id and len(drive.named("IO uploads")) == 1
    n = c.ensure_folder_path("IO uploads/Work/2026")
    assert drive.files[n.id]["name"] == "2026"
    assert len(drive.named("Work")) == 1


def test_upload_tree_recreates_folders_and_skips_nothing_silently(drive, tmp_path):
    root = tmp_path / "proj"
    (root / "sub" / "deep").mkdir(parents=True)
    (root / "a.txt").write_bytes(b"A")
    (root / "sub" / "b.txt").write_bytes(b"BB")
    (root / "sub" / "deep" / "c.txt").write_bytes(b"CCC")
    (root / ".hidden").write_bytes(b"h")
    c = make(drive)
    res = c.upload_tree(root, "root")
    assert res.files == 3 and res.bytes == 6 and res.skipped == [".hidden"]
    top = drive.named("proj")[0]
    assert drive.named("a.txt", top["id"])[0]["_content"] == b"A"
    sub = drive.named("sub", top["id"])[0]
    deep = drive.named("deep", sub["id"])[0]
    assert drive.named("c.txt", deep["id"])[0]["_content"] == b"CCC"


def test_upload_tree_into_existing_folder_renames_the_top_folder(drive, tmp_path):
    drive.folder("proj")
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.txt").write_bytes(b"A")
    res = make(drive).upload_tree(root, "root")
    assert res.folder.name == "proj (2)"
    assert len(drive.named("proj")) == 1


def test_tree_size_scan_for_the_confirmation(tmp_path):
    from io_assistant.drive.client import scan_tree

    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "a.txt").write_bytes(b"12345")
    (tmp_path / "d" / "b.txt").write_bytes(b"123")
    (tmp_path / "d" / ".git").mkdir()
    (tmp_path / "d" / ".git" / "x").write_bytes(b"zzzz")
    s = scan_tree(tmp_path / "d")
    assert (s.files, s.bytes) == (2, 8) and ".git" in s.skipped


# ---- failures -------------------------------------------------------------
def test_expired_access_token_is_refreshed_once(drive):
    c = make(drive)
    c.list_folder("root")
    assert len(drive.token_requests) == 1
    drive.expire_tokens()
    c.list_folder("root")
    assert len(drive.token_requests) == 2


def test_revoked_refresh_token_asks_to_reconnect(drive):
    c = make(drive)
    drive.revoke()
    with pytest.raises(DriveError) as e:
        c.list_folder("root")
    assert e.value.kind == "auth"
    assert "Connect Drive files" in e.value.message and "7 days" in e.value.message


def test_quota_error_on_upload_is_short_and_not_retried(drive, tmp_path):
    drive.storage_full = True
    src = tmp_path / "a.txt"
    src.write_bytes(b"x")
    c = make(drive)
    with pytest.raises(DriveError) as e:
        c.upload_file(src, "root")
    assert e.value.kind == "quota" and "full" in e.value.message.lower()
    assert sum(1 for m, p in drive.requests if "upload/drive" in p) == 1


def test_permission_error_message(drive):
    drive.fail_next("/drive/v3/files", 403, "insufficientFilePermissions")
    with pytest.raises(DriveError) as e:
        make(drive).list_folder("root")
    assert e.value.kind == "permission"


def test_insufficient_scope_says_reconnect(drive):
    drive.fail_next("/drive/v3/files", 403, "insufficientPermissions")
    with pytest.raises(DriveError) as e:
        make(drive).list_folder("root")
    assert e.value.kind == "scope" and "Connect Drive files" in e.value.message


def test_transient_errors_back_off_and_retry(drive):
    drive.fail_next("/drive/v3/files", 503, "backendError", times=2)
    drive.add("a.txt", b"x")
    sleeps = []
    c = make(drive, sleep=sleeps.append)
    assert [f.name for f in c.list_folder("root")] == ["a.txt"]
    assert len(sleeps) == 2 and sleeps[1] > sleeps[0]


def test_rate_limit_403_is_retried_then_gives_up(drive):
    drive.fail_next("/drive/v3/files", 403, "userRateLimitExceeded", times=99)
    sleeps = []
    c = make(drive, sleep=sleeps.append, retries=3)
    with pytest.raises(DriveError) as e:
        c.list_folder("root")
    assert e.value.kind == "rate" and len(sleeps) == 3


def test_network_down_is_a_friendly_error():
    ts = TokenSource("rt", "cid", "cs", token_uri="http://127.0.0.1:9/token")
    c = DriveClient(ts, api="http://127.0.0.1:9", sleep=lambda s: None, retries=1)
    with pytest.raises(DriveError) as e:
        c.list_folder("root")
    assert e.value.kind == "network"
