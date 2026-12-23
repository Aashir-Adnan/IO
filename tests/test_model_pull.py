"""service/modelpull.py: the user-initiated model download, driven through
Ollama's /api/pull stream against a fake local Ollama (real socket)."""
import threading
import time

import pytest

from io_assistant.service.modelpull import ModelPuller
from tests.fake_ollama import FakeOllama, layer


@pytest.fixture
def fake():
    made = []

    def make(**kw):
        f = FakeOllama(**kw)
        made.append(f)
        return f
    yield make
    for f in made:
        f.stop()


def run(url, models, **kw):
    updates, done = [], threading.Event()
    p = ModelPuller(url, on_update=updates.append, on_finish=lambda s: done.set(), min_push_s=0, **kw)
    assert p.start(models)
    assert done.wait(10), "pull never finished"
    return p, updates


def test_pull_reports_progress_then_succeeds(fake):
    f = fake(pull_script={"m:1": [
        {"status": "pulling manifest"}, layer(0, 1000), layer(250, 1000),
        layer(1000, 1000), {"status": "verifying sha256 digest"},
        {"status": "success"}]})
    p, ups = run(f.url, ["m:1"])
    assert p.state["state"] == "done"
    pulling = [u for u in ups if u["state"] == "pulling" and u["total"]]
    assert [u["percent"] for u in pulling] == sorted(u["percent"] for u in pulling)
    assert any(u["percent"] == 25 for u in pulling)
    assert pulling[-1]["total"] == 1000
    assert f.pulls and f.pulls[0]["model"] == "m:1"


def test_several_models_pull_in_order_with_overall_position(fake):
    f = fake()
    p, ups = run(f.url, ["a:1", "b:1"])
    assert [x["model"] for x in f.pulls] == ["a:1", "b:1"]
    assert {u["index"] for u in ups} >= {1, 2}
    assert p.state["state"] == "done"


def test_error_line_in_a_200_stream_is_an_error_with_a_code(fake):
    cases = {
        "write /root/.ollama/blobs: no space left on device": "disk",
        "pull model manifest: Get https://x: dial tcp: lookup x: no such host": "network",
        "pull model manifest: file does not exist": "not_found",
        "something odd": "failed",
    }
    for text, code in cases.items():
        f = fake(pull_script={"m:1": [{"status": "pulling manifest"}, {"error": text}]})
        p, _ = run(f.url, ["m:1"])
        assert p.state["state"] == "error" and p.state["error"] == code, text
        assert p.state["message"]


def test_http_error_is_a_failed_pull(fake):
    f = fake(pull_script={"m:1": ["HTTP 500"]})
    p, _ = run(f.url, ["m:1"])
    assert p.state["state"] == "error" and p.state["error"] == "failed"


def test_ollama_not_reachable_is_its_own_error():
    p, _ = run("http://127.0.0.1:9", ["m:1"])   # nothing listens on the discard port
    assert p.state["state"] == "error" and p.state["error"] == "ollama_down"


def test_cancel_stops_the_stream_and_is_not_an_error(fake):
    f = fake(step_delay=0.05, pull_script={"m:1": [layer(i, 100) for i in range(100)]
                                          + [{"status": "success"}]})
    ups, done = [], threading.Event()
    p = ModelPuller(f.url, on_update=ups.append, on_finish=lambda s: done.set())
    p.start(["m:1"])
    t0 = time.time()
    while not any(u["state"] == "pulling" and u["completed"] for u in ups):
        assert time.time() - t0 < 5
        time.sleep(0.02)
    p.cancel()
    assert done.wait(5)
    assert p.state["state"] == "cancelled"
    assert f.closed_early.wait(3), "the connection to Ollama was not closed"


def test_cannot_start_two_pulls_at_once(fake):
    f = fake(step_delay=0.05, pull_script={"m:1": [layer(i, 10) for i in range(20)]
                                          + [{"status": "success"}]})
    p = ModelPuller(f.url, on_update=lambda s: None)
    assert p.start(["m:1"])
    assert not p.start(["m:1"])
    p.cancel()


def test_pull_only_talks_to_the_configured_local_ollama(fake, monkeypatch):
    import socket
    seen = []
    real = socket.socket.connect

    def guard(self, address):
        seen.append(address[0] if isinstance(address, tuple) else address)
        return real(self, address)
    monkeypatch.setattr(socket.socket, "connect", guard)
    f = fake()
    run(f.url, ["m:1"])
    assert seen and set(seen) <= {"127.0.0.1", "::1", "localhost"}


def test_boot_runs_again_after_the_download_finishes_without_a_click(fake):
    """The launch screen's loop: boot fails on a missing model, the pull
    finishing sets `retry`, boot runs again and passes."""
    from io_assistant.service.bootstrap import BootstrapError
    from io_assistant.service.runner import boot_until_ready

    f = fake(pull_script={"m:1": [layer(5, 10), {"status": "success"}]})
    calls, shown = [], []
    retry = threading.Event()

    def boot(report):
        calls.append(1)
        if not any(n == "m:1" for n, _ in f.installed):
            raise BootstrapError("m:1 missing", kind="pull", models=("m:1",))

    def show(payload):
        shown.append(payload)
        puller = ModelPuller(f.url, on_update=lambda s: None,
                             on_finish=lambda s: retry.set() if s["state"] == "done" else None)
        puller.start([m["name"] for m in payload["models"]])

    assert boot_until_ready(boot, lambda *a: None, show_fail=show, retry=retry) is True
    assert len(calls) == 2 and shown[0]["kind"] == "pull"


def test_boot_gives_up_when_the_window_closes_or_no_retry():
    from io_assistant.service.bootstrap import BootstrapError
    from io_assistant.service.runner import boot_until_ready

    def bad(report):
        raise BootstrapError("x", retry=False)
    assert boot_until_ready(bad, None, show_fail=lambda p: None, retry=threading.Event()) is False

    def bad2(report):
        raise BootstrapError("x")
    assert boot_until_ready(bad2, None, show_fail=lambda p: None, retry=threading.Event(),
                            is_open=lambda: False) is False
