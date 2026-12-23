"""Chat turn bookkeeping (frontend/turns.js): a reply that arrives after the
user started or switched to another chat is stale and must not hijack it."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
node = shutil.which("node")
pytestmark = pytest.mark.skipif(node is None, reason="node not installed")


def _run(body: str):
    js = (f"import {{ createTurns, titleAfter, provisionalTitle, errorLine }} from "
          f"{json.dumps((FRONTEND / 'turns.js').as_uri())};\n"
          f"const out = (() => {{ {body} }})();\nconsole.log(JSON.stringify(out));")
    r = subprocess.run([node, "--input-type=module", "-e", js],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_reply_after_new_chat_is_stale():
    out = _run("""
      const t = createTurns();
      const a = t.sent(7);
      t.switchChat();                       // "New chat" while a reply is pending
      const head = t.head();
      return { stale: t.isStale(head), same: head === a, pendingHere: t.pendingHere() };
    """)
    assert out == {"stale": True, "same": True, "pendingHere": False}


def test_turns_answer_in_send_order_across_a_switch():
    out = _run("""
      const t = createTurns();
      t.sent(7);                 // old chat
      t.switchChat();
      t.sent(9);                 // new chat, queued behind the old reply
      const first = t.finish();
      const second = t.head();
      return { first: [first.conversationId, t.isStale(first)],
               second: [second.conversationId, t.isStale(second)],
               pendingHere: t.pendingHere() };
    """)
    assert out == {"first": [7, True], "second": [9, False], "pendingHere": True}


def test_current_reply_is_not_stale_and_finish_empties_queue():
    out = _run("""
      const t = createTurns();
      t.sent(null);
      const f = t.finish();
      return { stale: t.isStale(f), head: t.head(), pendingHere: t.pendingHere() };
    """)
    assert out == {"stale": False, "head": None, "pendingHere": False}


def test_finish_a_specific_turn_for_http_fallback():
    out = _run("""
      const t = createTurns();
      const a = t.sent(1), b = t.sent(1);
      const got = t.finish(b);
      return { got: got === b, head: t.head() === a };
    """)
    assert out == {"got": True, "head": True}


def test_clear_counts_current_turns_only():
    out = _run("""
      const t = createTurns();
      t.sent(1); t.switchChat(); t.sent(2); t.sent(2);
      const n = t.clear();
      return { n, head: t.head() };
    """)
    assert out == {"n": 2, "head": None}


@pytest.mark.parametrize("prev,frame,expected", [
    # same conversation, the service sent its title
    ({"conversationId": 3, "conversationTitle": "old"},
     {"conversation_id": 3, "conversation_title": "dinner plans"}, "dinner plans"),
    # same conversation, no title in the frame: keep the one we have
    ({"conversationId": 3, "conversationTitle": "dinner plans"},
     {"conversation_id": 3, "conversation_title": None}, "dinner plans"),
    # a different conversation never inherits the previous chat's title
    ({"conversationId": 3, "conversationTitle": "dinner plans"},
     {"conversation_id": 4, "conversation_title": None}, None),
    ({"conversationId": None, "conversationTitle": "dinner plans"},
     {"conversation_id": 4, "conversation_title": "new one"}, "new one"),
])
def test_title_after(prev, frame, expected):
    body = f"return titleAfter({json.dumps(prev)}, {json.dumps(frame)});"
    assert _run(body) == expected


def test_provisional_title_mirrors_the_service_rule():
    assert _run("return provisionalTitle('  ' + 'x'.repeat(100) + ' ');") == "x" * 80
    assert _run("return provisionalTitle('   ');") is None


@pytest.mark.parametrize("msg,calm", [
    ("The local model isn't running.", True),
    (None, False),
    ("", False),
    ("1 validation error for UtteranceIn\ntext\n  Field required", False),
    ("Traceback (most recent call last)", False),
    ("x" * 200, False),
])
def test_error_line_is_short_and_calm(msg, calm):
    out = _run(f"return errorLine({json.dumps(msg)});")
    fallback = "Something went wrong on my side. Try that again in a moment."
    assert out == (msg if calm else fallback)


def test_startup_resumes_the_services_active_chat_not_the_history_head():
    # the history list hides an empty "New chat"; startup must ask the service
    js = (f"import {{ Api }} from {json.dumps((FRONTEND / 'api.js').as_uri())};\n"
          "const seen = [];\n"
          "globalThis.fetch = async (u) => { seen.push(String(u)); "
          "return { ok: true, json: async () => ({ conversation_id: 9, title: null }) }; };\n"
          "const a = await Api('').activeConversation();\n"
          "console.log(JSON.stringify([a.conversation_id, seen[0].endsWith('/conversation/active')]));")
    r = subprocess.run([node, "--input-type=module", "-e", js], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [9, True]
