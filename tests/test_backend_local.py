import datetime as dt
import httpx
import pytest
from io_assistant.backend.local import LocalBackend, BackendParseError

def _patch_chat(monkeypatch, content: str):
    class FakeResp:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"message": {"content": content}}
    class FakeClient:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def post(self, url, json): FakeClient.last = json; return FakeResp()
    monkeypatch.setattr(httpx, "Client", FakeClient)
    return FakeClient

def test_route_parses_intent(config, monkeypatch):
    _patch_chat(monkeypatch, "STORE")
    assert LocalBackend(config).route("I ate at Arcadian") == "store"

def test_route_unknown_on_garbage(config, monkeypatch):
    _patch_chat(monkeypatch, "banana pudding")
    assert LocalBackend(config).route("???") == "unknown"

def test_extract_parses_result(config, monkeypatch):
    _patch_chat(monkeypatch, '{"people":[{"name":"Nafay","aliases":[],"confidence":0.9}],'
                             '"places":[],"items":[],"occasions":[],"records":[]}')
    r = LocalBackend(config).extract("saw Nafay", dt.datetime.now(dt.timezone.utc))
    assert r.people[0].name == "Nafay"

def test_extract_bad_json_raises(config, monkeypatch):
    _patch_chat(monkeypatch, "not json at all")
    with pytest.raises(BackendParseError):
        LocalBackend(config).extract("x", dt.datetime.now(dt.timezone.utc))

def test_chat_sets_num_thread_and_keep_alive(config, monkeypatch):
    fc = _patch_chat(monkeypatch, "QUERY")
    LocalBackend(config).route("what did I do today")
    assert "num_thread" in fc.last["options"]
    assert fc.last["keep_alive"] == "30s"


def test_chat_wraps_malformed_body(config, monkeypatch):
    from io_assistant.backend.local import LocalBackendError

    class FakeResp:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"error": "model 'x' not found"}
    class FakeClient:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def post(self, *a, **k): return FakeResp()
    monkeypatch.setattr(httpx, "Client", FakeClient)

    with pytest.raises(LocalBackendError):
        LocalBackend(config).route("hello")


def test_local_plan_parses_json(config, monkeypatch):
    _patch_chat(monkeypatch, '{"subqueries": [], "answer_shape": "text"}')
    out = LocalBackend(config).plan("what did I do", dt.datetime.now(dt.timezone.utc))
    assert out == {"subqueries": [], "answer_shape": "text"}


def test_local_plan_bad_json_raises(config, monkeypatch):
    _patch_chat(monkeypatch, "not json")
    with pytest.raises(BackendParseError):
        LocalBackend(config).plan("x", dt.datetime.now(dt.timezone.utc))


def test_local_phrase_returns_text(config, monkeypatch):
    _patch_chat(monkeypatch, "You did leg day yesterday.")
    out = LocalBackend(config).phrase("gym?", [{"title": "leg day"}], "text")
    assert out == "You did leg day yesterday."


def test_local_route_includes_context(config, monkeypatch):
    fc = _patch_chat(monkeypatch, "QUERY")
    LocalBackend(config).route("and Sana?", context="you: what about Nafay\nio: ok")
    user_msg = fc.last["messages"][-1]["content"]
    assert "Recent conversation" in user_msg and "Nafay" in user_msg


def test_local_extract_includes_context(config, monkeypatch):
    """Finding 2: the known-lists vocabulary must reach the extract prompt,
    not just route/plan/phrase."""
    fc = _patch_chat(monkeypatch, '{"people":[],"places":[],"items":[],"occasions":[],"records":[]}')
    LocalBackend(config).extract(
        "add Oppenheimer to my list", dt.datetime.now(dt.timezone.utc),
        context="Known lists (reuse the exact slug):\n- watchlist")
    user_msg = fc.last["messages"][-1]["content"]
    assert "Known lists" in user_msg and "watchlist" in user_msg


def test_local_extract_context_empty_when_none(config, monkeypatch):
    """render_context() is a no-op when no context is passed — the static
    'reuse a known list's slug' rule always appears, but the actual
    Recent-conversation/known-lists block must not."""
    fc = _patch_chat(monkeypatch, '{"people":[],"places":[],"items":[],"occasions":[],"records":[]}')
    LocalBackend(config).extract("saw Nafay", dt.datetime.now(dt.timezone.utc))
    user_msg = fc.last["messages"][-1]["content"]
    assert "Recent conversation" not in user_msg


def test_local_acknowledge_returns_line(config, monkeypatch):
    _patch_chat(monkeypatch, "Logged your dinner with Nafay.")
    assert LocalBackend(config).acknowledge('event "dinner"; with Nafay') == "Logged your dinner with Nafay."


def test_chat_disables_thinking(config, monkeypatch):
    # Qwen3-style hybrid models reason before answering unless told not to;
    # IO's calls are short JSON/phrase jobs, so thinking is pure latency.
    fc = _patch_chat(monkeypatch, "QUERY")
    LocalBackend(config).route("what did I do today")
    assert fc.last["think"] is False


# ── one loaded model for every call (no reload between planner and agent) ──

def test_planner_and_agent_calls_share_one_context(config, monkeypatch):
    """Ollama reloads the model whenever num_ctx changes, so the planner's
    calls and the agent's must ask for the same context."""
    fc = _patch_chat(monkeypatch, "QUERY")
    b = LocalBackend(config)
    b.route("what did I do today")
    planner_ctx = fc.last["options"].get("num_ctx")
    assert planner_ctx == config.agent.num_ctx

    class Resp:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"message": {"role": "assistant", "content": "ok"}}
    fc.post = lambda self, url, json: (setattr(fc, "last", json), Resp())[1]
    b.agent_step([{"role": "user", "content": "hi"}], [])
    assert fc.last["options"]["num_ctx"] == planner_ctx


def test_warm_loads_the_model_with_the_shared_options(config, monkeypatch):
    fc = _patch_chat(monkeypatch, "")
    LocalBackend(config).warm()
    assert fc.last["model"] == config.backend.instruct_model
    assert fc.last["messages"] == []                  # load only, no generation
    assert fc.last["keep_alive"] == config.backend.ollama_keep_alive
    assert fc.last["options"]["num_ctx"] == config.agent.num_ctx


def test_release_unloads_the_model(config, monkeypatch):
    fc = _patch_chat(monkeypatch, "")
    LocalBackend(config).release()
    assert fc.last["model"] == config.backend.instruct_model
    assert fc.last["keep_alive"] == 0


def test_local_split_message_parses_parts(config, monkeypatch):
    fc = _patch_chat(monkeypatch, '{"parts": ["I need to buy milk", "I called mom"]}')
    from io_assistant.backend.local import LocalBackend
    parts = LocalBackend(config).split_message("I need to buy milk and I called mom")
    assert parts == ["I need to buy milk", "I called mom"]


@pytest.mark.parametrize("raw", ["not json", '{"parts": "x"}', '{"parts": [1, 2]}', "[]"])
def test_local_split_message_bad_output_raises(config, monkeypatch, raw):
    _patch_chat(monkeypatch, raw)
    from io_assistant.backend.local import LocalBackend
    with pytest.raises(BackendParseError):
        LocalBackend(config).split_message("a and b")


def test_every_call_is_seeded_for_repeatable_output(config, monkeypatch):
    fc = _patch_chat(monkeypatch, "STORE")
    LocalBackend(config).route("x")
    assert fc.last["options"]["temperature"] == 0 and isinstance(fc.last["options"]["seed"], int)


def test_label_names_constrains_output_to_the_names_asked(config, monkeypatch):
    fc = _patch_chat(monkeypatch, '{"Sara": "person", "Lahore": "place", "Ghost": "person", "TUF": "weird"}')
    out = LocalBackend(config).label_names(["Sara", "Lahore", "TUF"], "My sister Sara lives in Lahore.")
    assert out == {"Sara": "person", "Lahore": "place", "TUF": "other"}
    schema = fc.last["format"]
    assert schema["required"] == ["Sara", "Lahore", "TUF"] and schema["additionalProperties"] is False
    assert set(schema["properties"]["Sara"]["enum"]) == {"person", "place", "thing", "organisation", "other"}
    assert "Sara" in fc.last["messages"][1]["content"]


def test_label_names_with_nothing_to_label_makes_no_call(config, monkeypatch):
    fc = _patch_chat(monkeypatch, "{}")
    fc.last = None
    assert LocalBackend(config).label_names([], "text") == {}
    assert fc.last is None


def test_bad_label_json_raises(config, monkeypatch):
    _patch_chat(monkeypatch, "nope")
    with pytest.raises(BackendParseError):
        LocalBackend(config).label_names(["Sara"], "Sara")


def test_model_override_and_short_keep_alive_for_a_second_model(config, monkeypatch):
    fc = _patch_chat(monkeypatch, "{}")
    LocalBackend(config, model="qwen3:8b").label_names(["A"], "A")
    assert fc.last["model"] == "qwen3:8b" and fc.last["keep_alive"] == "30s"
    LocalBackend(config, model=config.backend.instruct_model).route("x")
    assert fc.last["keep_alive"] == config.backend.ollama_keep_alive
