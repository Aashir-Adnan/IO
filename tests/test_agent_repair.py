"""Deterministic tool-call repair: recover calls a local model wrote as text,
and fix the usual JSON damage. Pure functions — no model, no database."""
from __future__ import annotations

import pytest

from io_assistant.agent.repair import recover_calls, repair_json

TOOLS = {"list_dir", "glob", "grep", "read_file", "stat", "write_file"}


def calls(text):
    return [(c[0], c[1]) for c in recover_calls(text, TOOLS)]


# --- repair_json ----------------------------------------------------------

@pytest.mark.parametrize("raw, want", [
    ('{"a": 1}', {"a": 1}),
    ('{"a": 1,}', {"a": 1}),                                      # trailing comma
    ('{"a": [1, 2,],}', {"a": [1, 2]}),
    ("{'path': '~/notes'}", {"path": "~/notes"}),                 # single quotes
    ("{'q': 'say \"hi\"'}", {"q": 'say "hi"'}),                   # " inside '...'
    ("{'q': 'it\\'s'}", {"q": "it's"}),                           # escaped '
    ('{path: "~/a", depth: 2}', {"path": "~/a", "depth": 2}),     # unquoted keys
    ('{"path": "~/a"', {"path": "~/a"}),                          # unclosed brace
    ('{"a": {"b": [1, 2', {"a": {"b": [1, 2]}}),                  # nested unclosed
    ('{"path": "~/a', {"path": "~/a"}),                           # unclosed string
    ('{"a": True, "b": None, "c": False}', {"a": True, "b": None, "c": False}),
    ('{"a": "x, y: z", }', {"a": "x, y: z"}),                     # commas/colons in strings
    ('{"a": "line\nbreak"}', {"a": "line\nbreak"}),               # raw newline in string
    ('{"a": "x",\n}\n', {"a": "x"}),
])
def test_repair_json_fixes_common_damage(raw, want):
    assert repair_json(raw) == want


@pytest.mark.parametrize("raw", ["", "hello there", "{{{:::", "[1, 2"])
def test_repair_json_returns_none_or_non_dict_for_junk(raw):
    v = repair_json(raw)
    assert v is None or not isinstance(v, dict)


def test_repair_json_leaves_valid_json_untouched():
    raw = '{"pattern": "(?i)rent\\\\b", "root": "~/Documents"}'
    assert repair_json(raw) == {"pattern": "(?i)rent\\b", "root": "~/Documents"}


# --- recover_calls: formats ----------------------------------------------

def test_qwen_tool_call_tags():
    t = '<tool_call>\n{"name": "list_dir", "arguments": {"path": "~/Documents"}}\n</tool_call>'
    assert calls(t) == [("list_dir", {"path": "~/Documents"})]


def test_qwen_tags_with_damaged_json():
    t = "<tool_call>{'name': 'grep', 'arguments': {'pattern': 'rent', 'root': '~',}}</tool_call>"
    assert calls(t) == [("grep", {"pattern": "rent", "root": "~"})]


def test_qwen_tags_missing_closer_and_brace():
    t = 'Let me look.\n<tool_call>\n{"name": "stat", "arguments": {"path": "~/a"}'
    assert calls(t) == [("stat", {"path": "~/a"})]


def test_two_tagged_calls_and_a_list_inside_tags():
    t = ('<tool_call>{"name": "stat", "arguments": {"path": "~/a"}}</tool_call>\n'
         '<tool_call>[{"name": "stat", "arguments": {"path": "~/b"}}]</tool_call>')
    assert calls(t) == [("stat", {"path": "~/a"}), ("stat", {"path": "~/b"})]


def test_pipe_tool_call_tags():
    t = '<|tool_call|>{"name": "stat", "arguments": {"path": "~/a"}}<|/tool_call|>'
    assert calls(t) == [("stat", {"path": "~/a"})]


def test_plain_json_whole_message():
    assert calls('{"name": "read_file", "arguments": {"path": "~/lease.md"}}') == [
        ("read_file", {"path": "~/lease.md"})]


def test_llama_function_json_with_parameters():
    t = '{"type": "function", "name": "glob", "parameters": {"pattern": "**/*.pdf", "root": "~"}}'
    assert calls(t) == [("glob", {"pattern": "**/*.pdf", "root": "~"})]


def test_openai_style_nested_function_object():
    t = '{"function": {"name": "stat", "arguments": "{\\"path\\": \\"~/a\\"}"}}'
    assert calls(t) == [("stat", {"path": "~/a"})]


def test_json_after_prose():
    t = 'I will list the folder first.\n{"name": "list_dir", "arguments": {"path": "~"}}'
    assert calls(t) == [("list_dir", {"path": "~"})]


def test_fenced_json_block():
    t = 'Sure:\n```json\n{"name": "grep", "arguments": {"pattern": "Ali", "root": "~/notes"}}\n```'
    assert calls(t) == [("grep", {"pattern": "Ali", "root": "~/notes"})]


def test_fenced_array_and_alias_fields():
    t = '```\n[{"tool": "stat", "args": {"path": "~/a"}}, {"tool": "stat", "input": {"path": "~/b"}}]\n```'
    assert calls(t) == [("stat", {"path": "~/a"}), ("stat", {"path": "~/b"})]


def test_arguments_given_as_json_string():
    t = '<tool_call>{"name": "stat", "arguments": "{\\"path\\": \\"~/a\\"}"}</tool_call>'
    assert calls(t) == [("stat", {"path": "~/a"})]


def test_arguments_given_as_damaged_json_string():
    t = '<tool_call>{"name": "stat", "arguments": "{\'path\': \'~/a\',}"}</tool_call>'
    assert calls(t) == [("stat", {"path": "~/a"})]


def test_gemma4_native_block():
    t = '<|tool_call>call:read_file{path:<|"|>~/a, b.txt<|"|>,offset:10}<tool_call|>'
    assert calls(t) == [("read_file", {"path": "~/a, b.txt", "offset": 10})]


def test_gemma4_unquoted_value_falls_back_to_string():
    t = '<|tool_call>call:list_dir{path:~/Documents}<tool_call|>'
    assert calls(t) == [("list_dir", {"path": "~/Documents"})]


def test_gemma_tool_code_python_call():
    t = '```tool_code\nprint(default_api.grep(pattern="rent", root="~/Documents"))\n```'
    assert calls(t) == [("grep", {"pattern": "rent", "root": "~/Documents"})]


def test_python_call_list():
    t = '[list_dir(path="~"), stat(path="~/a")]'
    assert calls(t) == [("list_dir", {"path": "~"}), ("stat", {"path": "~/a"})]


def test_xml_function_block():
    t = '<function=read_file><parameter=path>~/lease.md</parameter></function>'
    assert calls(t) == [("read_file", {"path": "~/lease.md"})]


def test_name_case_is_normalised_when_unambiguous():
    assert calls('{"name": "Read_File", "arguments": {"path": "~/a"}}') == [
        ("read_file", {"path": "~/a"})]


def test_think_block_is_ignored():
    t = ('<think>maybe {"name": "stat", "arguments": {"path": "~/wrong"}}</think>\n'
         '<tool_call>{"name": "stat", "arguments": {"path": "~/right"}}</tool_call>')
    assert calls(t) == [("stat", {"path": "~/right"})]


def test_exact_duplicates_are_dropped():
    one = '<tool_call>{"name": "stat", "arguments": {"path": "~/a"}}</tool_call>'
    assert calls(one + "\n" + one) == [("stat", {"path": "~/a"})]


def test_zero_argument_call_kept():
    assert calls('{"name": "stat", "arguments": {}}') == [("stat", {})]


# --- recover_calls: what stays text --------------------------------------

@pytest.mark.parametrize("text", [
    "Your lease renews on 2027-03-31 and the rent is $1,450.",
    '{"name": "Ali", "arguments": {"x": 1}}',                     # not a tool
    '{"name": "delete_everything", "arguments": {}}',              # not offered
    "Here is the JSON you asked for: {\"rent\": 1450, \"due\": \"1st\"}",
    '```json\n{"rent": 1450}\n```',
    "I'll use read_file next.",
    "Call print(x) to debug.",
    '<tool_call>not json at all</tool_call>',
    '{"name": "stat", "arguments": "none"}',                      # args not an object
])
def test_unrecognised_content_stays_text(text):
    assert recover_calls(text, TOOLS) == []


def test_recovery_needs_offered_tools():
    assert recover_calls('{"name": "stat", "arguments": {"path": "~"}}', set()) == []
