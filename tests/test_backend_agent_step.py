"""agent_step wire formats: neutral transcript <-> Ollama / Anthropic tool calling."""
from __future__ import annotations

import json
from types import SimpleNamespace

import httpx

from io_assistant.agent.tools import READ_TOOLS
from io_assistant.agent.types import ToolCall

TRANSCRIPT = [
    {"role": "system", "content": "sys"},
    {"role": "user", "content": "when does my lease renew?"},
    {"role": "assistant", "content": "", "tool_calls": [
        ToolCall("c1", "read_file", {"path": "~/lease.md"}),
        ToolCall("c2", "stat", {"path": "~/lease.md"})]},
    {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": "1\tRent"},
    {"role": "tool", "tool_call_id": "c2", "name": "stat", "content": "file, 10 bytes"},
]


# --- Ollama ---------------------------------------------------------------

def _ollama(monkeypatch, message: dict):
    class FakeResp:
        def raise_for_status(self): pass
        def json(self): return {"message": message}

    class FakeClient:
        last = None
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def post(self, url, json):
            FakeClient.last = json
            return FakeResp()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    return FakeClient


def test_local_sends_tools_transcript_and_agent_ctx(config, monkeypatch):
    from io_assistant.backend.local import LocalBackend
    fc = _ollama(monkeypatch, {"role": "assistant", "content": "Renews in March."})
    turn = LocalBackend(config).agent_step(TRANSCRIPT, list(READ_TOOLS))
    body = fc.last
    assert body["think"] is False and body["options"]["num_ctx"] == config.agent.num_ctx
    assert "format" not in body                        # tool calling, not JSON mode
    assert {t["function"]["name"] for t in body["tools"]} >= {"read_file", "grep"}
    asst = body["messages"][2]
    assert asst["tool_calls"][0]["function"] == {"name": "read_file",
                                                 "arguments": {"path": "~/lease.md"}}
    assert body["messages"][3] == {"role": "tool", "content": "1\tRent", "tool_name": "read_file"}
    assert turn.text == "Renews in March." and turn.tool_calls == []


def test_local_parses_native_tool_calls(config, monkeypatch):
    from io_assistant.backend.local import LocalBackend
    _ollama(monkeypatch, {"role": "assistant", "content": "", "tool_calls": [
        {"id": "x9", "function": {"name": "grep",
                                  "arguments": {"pattern": "rent", "root": "~"}}},
        {"function": {"name": "stat", "arguments": json.dumps({"path": "~/a"})}},
    ]})
    turn = LocalBackend(config).agent_step(TRANSCRIPT[:2], list(READ_TOOLS))
    assert [c.name for c in turn.tool_calls] == ["grep", "stat"]
    assert turn.tool_calls[0].id == "x9"
    assert turn.tool_calls[1].args == {"path": "~/a"}        # string args decoded
    assert turn.tool_calls[1].id                             # id synthesised


def test_local_recovers_a_tool_call_written_as_text(config, monkeypatch):
    from io_assistant.backend.local import LocalBackend
    _ollama(monkeypatch, {"role": "assistant", "content":
            '<tool_call>\n{"name": "list_dir", "arguments": {"path": "~/Documents"}}\n</tool_call>'})
    turn = LocalBackend(config).agent_step(TRANSCRIPT[:2], list(READ_TOOLS))
    assert [(c.name, c.args) for c in turn.tool_calls] == [("list_dir", {"path": "~/Documents"})]
    assert turn.text == ""


def test_local_text_naming_an_unknown_tool_stays_text(config, monkeypatch):
    from io_assistant.backend.local import LocalBackend
    _ollama(monkeypatch, {"role": "assistant",
                          "content": '{"name": "Ali", "arguments": "none"}'})
    turn = LocalBackend(config).agent_step(TRANSCRIPT[:2], list(READ_TOOLS))
    assert turn.tool_calls == [] and "Ali" in turn.text


def test_local_repairs_damaged_native_arguments(config, monkeypatch):
    from io_assistant.backend.local import LocalBackend
    _ollama(monkeypatch, {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": "stat", "arguments": "{'path': '~/a',}"}}]})
    turn = LocalBackend(config).agent_step(TRANSCRIPT[:2], list(READ_TOOLS))
    assert [(c.name, c.args) for c in turn.tool_calls] == [("stat", {"path": "~/a"})]
    assert turn.repaired


def test_local_falls_back_to_content_when_native_call_is_invalid(config, monkeypatch):
    from io_assistant.backend.local import LocalBackend
    _ollama(monkeypatch, {"role": "assistant",
                          "content": '```json\n{"name": "grep", "arguments": '
                                     '{"pattern": "rent", "root": "~",}}\n```',
                          "tool_calls": [{"function": {"name": "grep", "arguments": "{oops"}}]})
    turn = LocalBackend(config).agent_step(TRANSCRIPT[:2], list(READ_TOOLS))
    assert [(c.name, c.args) for c in turn.tool_calls] == [("grep", {"pattern": "rent", "root": "~"})]
    assert turn.repaired and turn.text == ""


def test_local_keeps_an_invalid_native_call_for_validation_when_nothing_recovers(
        config, monkeypatch):
    # The loop's validate_args then reports the bad call back to the model.
    from io_assistant.backend.local import LocalBackend
    _ollama(monkeypatch, {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": "grep", "arguments": "not json"}}]})
    turn = LocalBackend(config).agent_step(TRANSCRIPT[:2], list(READ_TOOLS))
    assert [(c.name, c.args) for c in turn.tool_calls] == [("grep", {})]


def test_parse_ollama_strict_mode_skips_repair():
    from io_assistant.agent.wire import parse_ollama
    names = {t.name for t in READ_TOOLS}
    msg = {"role": "assistant",
           "content": '<tool_call>{"name": "stat", "arguments": {"path": "~/a"}}</tool_call>'}
    assert parse_ollama(msg, names, repair=False).tool_calls == []
    assert parse_ollama(msg, names).tool_calls[0].args == {"path": "~/a"}
    clean = {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": "stat", "arguments": {"path": "~/a"}}}]}
    turn = parse_ollama(clean, names)
    assert turn.tool_calls[0].args == {"path": "~/a"} and not turn.repaired


def test_recovered_call_still_goes_through_validation_and_the_gate(config, tmp_path):
    # Repair proposes; FsTools.run validates args and checks the AccessGate.
    import pytest as _pytest
    from io_assistant.agent.fs import FsTools
    from io_assistant.agent.tools import ToolArgError, ToolError
    from io_assistant.agent.wire import parse_ollama
    from io_assistant.files.paths import AccessGate
    (tmp_path / "Documents").mkdir()
    files = config.files.model_copy(update={"allowlist_roots": [str(tmp_path / "Documents")]})
    tools = FsTools(AccessGate(files), files, config.agent, registered_keys=lambda: set(),
                    home=tmp_path, undo_root=tmp_path / ".undo")
    names = {t.name for t in READ_TOOLS}
    outside = parse_ollama({"content": "{'name': 'list_dir', 'arguments': {'path': '/etc',}}"},
                           names).tool_calls[0]
    with _pytest.raises(ToolError):
        tools.run(outside.name, outside.args)
    missing = parse_ollama({"content": '{"name": "grep", "arguments": {"pattern": "x"}}'},
                           names).tool_calls[0]
    with _pytest.raises(ToolArgError):
        tools.run(missing.name, missing.args)


def test_local_with_no_tools_omits_the_tools_key(config, monkeypatch):
    from io_assistant.backend.local import LocalBackend
    fc = _ollama(monkeypatch, {"role": "assistant", "content": "final"})
    LocalBackend(config).agent_step(TRANSCRIPT, [])
    assert "tools" not in fc.last


# --- Anthropic ------------------------------------------------------------

class _Msgs:
    def __init__(self, content):
        self._content = content
        self.last = None

    def create(self, **kw):
        self.last = kw
        return SimpleNamespace(content=self._content)


def _anthropic(config, content):
    from io_assistant.backend.anthropic_backend import AnthropicBackend
    msgs = _Msgs(content)
    return AnthropicBackend(config, client=SimpleNamespace(messages=msgs)), msgs


def test_anthropic_converts_transcript_to_tool_use_blocks(config):
    be, msgs = _anthropic(config, [SimpleNamespace(type="text", text="Renews in March.")])
    turn = be.agent_step(TRANSCRIPT, list(READ_TOOLS))
    kw = msgs.last
    assert kw["system"] == "sys"
    assert {t["name"] for t in kw["tools"]} >= {"read_file"}
    assert "input_schema" in kw["tools"][0]
    m = kw["messages"]
    assert m[0] == {"role": "user", "content": "when does my lease renew?"}
    assert m[1]["role"] == "assistant"
    assert m[1]["content"][0] == {"type": "tool_use", "id": "c1", "name": "read_file",
                                  "input": {"path": "~/lease.md"}}
    # consecutive tool results merge into ONE user message
    assert m[2]["role"] == "user" and [b["tool_use_id"] for b in m[2]["content"]] == ["c1", "c2"]
    assert len(m) == 3
    assert turn.text == "Renews in March."


def test_anthropic_parses_tool_use(config):
    be, _ = _anthropic(config, [
        SimpleNamespace(type="text", text="Let me look."),
        SimpleNamespace(type="tool_use", id="tu_1", name="grep",
                        input={"pattern": "rent", "root": "~"}),
    ])
    turn = be.agent_step(TRANSCRIPT[:2], list(READ_TOOLS))
    assert turn.tool_calls == [ToolCall("tu_1", "grep", {"pattern": "rent", "root": "~"})]


def test_anthropic_with_no_tools_omits_tools(config):
    be, msgs = _anthropic(config, [SimpleNamespace(type="text", text="final")])
    be.agent_step(TRANSCRIPT, [])
    assert "tools" not in msgs.last


def test_hybrid_sends_agent_steps_to_the_cloud():
    from io_assistant.backend.hybrid import HybridBackend

    class Spy:
        def __init__(self): self.n = 0
        def agent_step(self, messages, tools):
            self.n += 1
            return "ok"

    local, cloud = Spy(), Spy()
    assert HybridBackend(local, cloud).agent_step([], []) == "ok"
    assert cloud.n == 1 and local.n == 0
