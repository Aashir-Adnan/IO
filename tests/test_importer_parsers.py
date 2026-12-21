from __future__ import annotations

import io
import json
import zipfile
from datetime import timezone

import pytest

from io_assistant.importer.parsers import ImportFormatError, detect, load_export
from io_assistant.importer.safezip import ExportTooLarge, read_members
from tests.importer_fixtures import (
    GEMINI_HTML, chatgpt_export, claude_export, dumps, gemini_export, zip_bytes,
)


def _write(tmp_path, name, data):
    p = tmp_path / name
    p.write_bytes(data if isinstance(data, bytes) else data.encode())
    return p


def _texts(exp):
    return [t.text for c in exp.conversations for t in c.turns]


# --- detection by shape, not name -------------------------------------------

def test_detect_by_shape():
    assert detect(chatgpt_export()) == "chatgpt"
    assert detect(claude_export()) == "claude"
    assert detect(gemini_export()) == "gemini"
    assert detect([{"foo": 1}]) is None
    assert detect({"not": "a list"}) is None


def test_name_is_ignored(tmp_path):
    p = _write(tmp_path, "conversations.json", dumps(gemini_export()))
    assert load_export(p).service == "gemini"


# --- ChatGPT -----------------------------------------------------------------

def test_chatgpt_active_branch_user_turns_only(tmp_path):
    exp = load_export(_write(tmp_path, "x.json", dumps(chatgpt_export())))
    assert exp.service == "chatgpt"
    texts = _texts(exp)
    assert "My wife Sara and I just moved to Lahore." in texts
    assert not any("ABANDONED" in t for t in texts)          # off-branch
    assert not any("Congratulations" in t for t in texts)    # assistant
    assert "I work at Acme as a data engineer." in texts      # multimodal str part
    assert exp.total_messages == 5 and exp.user_messages == 4
    t = exp.conversations[0].turns[0]
    assert t.at is not None and t.at.tzinfo is not None


def test_chatgpt_zip_with_split_parts(tmp_path):
    convs = chatgpt_export()
    z = zip_bytes({
        "export/conversations-000.json": dumps(convs[:1]),
        "export/conversations-001.json": dumps(convs[1:]),
        "export/chat.html": "<html></html>",
        "export/file-abc.png": b"\x89PNG....",
    })
    exp = load_export(_write(tmp_path, "whatever.zip", z))
    assert exp.service == "chatgpt" and len(exp.conversations) == 2


def test_chatgpt_custom_instructions_kept(tmp_path):
    conv = chatgpt_export()[0]
    conv["mapping"]["c1-n0"]["children"] = []
    conv["mapping"]["ci"] = {"id": "ci", "parent": "root", "children": [], "message": {
        "author": {"role": "user"}, "create_time": None,
        "content": {"content_type": "user_editable_context",
                    "user_profile": "I'm a teacher in Leeds.", "user_instructions": "Be brief."}}}
    conv["mapping"]["root"]["children"].insert(0, "ci")
    conv["mapping"]["c1-n0"]["parent"] = "ci"
    conv["mapping"]["ci"]["children"] = ["c1-n0"]
    exp = load_export(_write(tmp_path, "x.json", dumps([conv])))
    assert "I'm a teacher in Leeds." in _texts(exp)
    assert "Be brief." not in _texts(exp)


# --- Claude ------------------------------------------------------------------

def test_claude_human_turns(tmp_path):
    z = zip_bytes({"conversations.json": dumps(claude_export()), "users.json": "[]"})
    exp = load_export(_write(tmp_path, "data-2025.zip", z))
    assert exp.service == "claude"
    assert _texts(exp) == ["I live in Berlin with my dog Rex.", "My mum Hina visits every December."]
    assert exp.conversations[0].turns[0].at.year == 2025


# --- Gemini ------------------------------------------------------------------

def test_gemini_json_prompts_only(tmp_path):
    z = zip_bytes({"Takeout/My Activity/Gemini Apps/MyActivity.json": dumps(gemini_export())})
    exp = load_export(_write(tmp_path, "takeout.zip", z))
    assert exp.service == "gemini"
    assert _texts(exp) == [
        "My sister Sara is a doctor in Karachi.",
        "Ich wohne in Wien. My birthday is June 9.",
    ]
    assert exp.total_messages == 4


def test_gemini_html(tmp_path):
    exp = load_export(_write(tmp_path, "MyActivity.html", GEMINI_HTML))
    assert exp.service == "gemini"
    assert _texts(exp) == ["I work at Globex & my boss is Tariq."]
    assert exp.conversations[0].turns[0].at.month == 3


# --- untrusted input ---------------------------------------------------------

def test_not_an_export(tmp_path):
    with pytest.raises(ImportFormatError):
        load_export(_write(tmp_path, "x.json", '[{"a": 1}]'))
    with pytest.raises(ImportFormatError):
        load_export(_write(tmp_path, "x.json", "not json"))
    with pytest.raises(ImportFormatError):
        load_export(_write(tmp_path, "x.zip", zip_bytes({"readme.txt": "hi"})))


def test_zip_bomb_capped(tmp_path):
    big = b"[" + b" " * (5 * 1024 * 1024) + b"]"
    p = _write(tmp_path, "b.zip", zip_bytes({"conversations.json": big}))
    with pytest.raises(ExportTooLarge):
        list(read_members(p, max_member=1024 * 1024))


def test_bare_file_capped_while_reading(tmp_path):
    p = _write(tmp_path, "conversations.json", b"[" + b" " * 4096 + b"]")
    with pytest.raises(ExportTooLarge):
        list(read_members(p, max_member=1024))


def test_corrupt_zip_is_a_format_error(tmp_path):
    raw = bytearray(zip_bytes({"conversations.json": dumps(claude_export())}))
    i = raw.find(b"conversations.json") + 40      # scribble over the payload
    raw[i:i + 20] = b"\x00" * 20
    with pytest.raises(ImportFormatError):
        load_export(_write(tmp_path, "c.zip", bytes(raw)))


def test_traversal_names_never_touch_disk(tmp_path):
    z = zip_bytes({"../../evil/conversations.json": dumps(claude_export())})
    p = _write(tmp_path, "t.zip", z)
    exp = load_export(p)                      # read in memory, never extracted
    assert exp.service == "claude"
    assert not (tmp_path.parent / "evil").exists()


def test_too_many_members(tmp_path):
    z = zip_bytes({f"f{i}.json": "[]" for i in range(30)})
    with pytest.raises(ExportTooLarge):
        list(read_members(_write(tmp_path, "m.zip", z), max_members=10))
