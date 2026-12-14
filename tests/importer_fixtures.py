"""Synthetic ChatGPT / Claude / Gemini exports for the importer tests.

Shapes follow the real exports (see docs/importing-ai-exports.md); contents are
made up. `realistic_chatgpt()` is a bigger mixed export (code, pastes, plain
questions, duplicates, a few personal facts) used to measure the reduction."""
from __future__ import annotations

import io
import json
import zipfile

T0 = 1714000000.0  # 2024-04-24T23:06:40Z


def _cg_conv(cid: str, title: str, turns: list[tuple[str, str]], t0: float = T0,
             branch: list[tuple[str, str]] | None = None) -> dict:
    """A ChatGPT conversation: a linear chain of (role, text), plus an optional
    abandoned branch hanging off the first node that must NOT be read."""
    mapping: dict = {"root": {"id": "root", "message": None, "parent": None, "children": []}}
    parent = "root"
    for i, (role, text) in enumerate(turns):
        nid = f"{cid}-n{i}"
        mapping[nid] = {
            "id": nid, "parent": parent, "children": [],
            "message": {
                "id": nid, "author": {"role": role, "name": None, "metadata": {}},
                "create_time": t0 + i * 60,
                "content": {"content_type": "text", "parts": [text]},
                "status": "finished_successfully", "metadata": {},
            },
        }
        mapping[parent]["children"].append(nid)
        parent = nid
    if branch:
        bp = f"{cid}-n0"
        for j, (role, text) in enumerate(branch):
            nid = f"{cid}-b{j}"
            mapping[nid] = {"id": nid, "parent": bp, "children": [], "message": {
                "id": nid, "author": {"role": role}, "create_time": t0 + 5,
                "content": {"content_type": "text", "parts": [text]}}}
            mapping[bp]["children"].append(nid)
            bp = nid
    return {"title": title, "create_time": t0, "update_time": t0 + 999,
            "mapping": mapping, "current_node": parent, "id": cid,
            "conversation_id": cid, "moderation_results": []}


def chatgpt_export() -> list:
    convs = [
        _cg_conv("c1", "Family", [
            ("user", "My wife Sara and I just moved to Lahore."),
            ("assistant", "Congratulations on the move!"),
            ("user", "What's a good gift for my brother Ali? His birthday is March 3."),
        ], branch=[("user", "ABANDONED BRANCH my cousin Zed")]),
        _cg_conv("c2", "Code", [
            ("user", "Fix this:\n```python\nprint('my wife')\n```"),
        ], t0=T0 + 86400),
    ]
    # custom instructions + an image part in a multimodal message
    convs[1]["mapping"]["c2-n0"]["children"].append("c2-x")
    convs[1]["mapping"]["c2-x"] = {"id": "c2-x", "parent": "c2-n0", "children": [], "message": {
        "id": "c2-x", "author": {"role": "user"}, "create_time": T0 + 86500,
        "content": {"content_type": "multimodal_text", "parts": [
            {"content_type": "image_asset_pointer", "asset_pointer": "file-service://x"},
            "I work at Acme as a data engineer."]}}}
    convs[1]["current_node"] = "c2-x"
    return convs


def claude_export() -> list:
    return [
        {"uuid": "u1", "name": "Trip", "created_at": "2025-01-02T10:00:00.000000Z",
         "updated_at": "2025-01-02T11:00:00.000000Z", "account": {"uuid": "a"},
         "chat_messages": [
             {"uuid": "m1", "sender": "human", "text": "I live in Berlin with my dog Rex.",
              "created_at": "2025-01-02T10:00:00.000000Z", "content": [], "attachments": [], "files": []},
             {"uuid": "m2", "sender": "assistant", "text": "Berlin is lovely.",
              "created_at": "2025-01-02T10:00:05.000000Z", "content": [], "attachments": [], "files": []},
             {"uuid": "m3", "sender": "human", "text": "",
              "content": [{"type": "text", "text": "My mum Hina visits every December."}],
              "created_at": "2025-01-02T10:05:00.000000Z", "attachments": [], "files": []},
         ]},
    ]


def gemini_export() -> list:
    return [
        {"header": "Gemini Apps", "title": "Prompted My sister Sara is a doctor in Karachi.",
         "time": "2025-03-01T10:00:00.000Z", "products": ["Gemini Apps"],
         "activityControls": ["Gemini Apps Activity"],
         "safeHtmlItem": [{"html": "<p>That's great.</p>"}]},
        {"header": "Gemini Apps", "title": "Eingegebener Prompt: Ich wohne in Wien. My birthday is June 9.",
         "time": "2025-03-02T10:00:00.000Z", "products": ["Gemini Apps"],
         "safeHtmlItem": [{"html": "<p>ok</p>"}]},
        {"header": "Gemini Apps", "title": "Gave feedback: Good response",
         "time": "2025-03-02T10:01:00.000Z", "products": ["Gemini Apps"]},
        {"header": "Gemini Apps", "title": "Used an Assistant feature",
         "time": "2025-03-02T10:02:00.000Z", "products": ["Gemini Apps"]},
    ]


GEMINI_HTML = """<html><body><div class="mdl-grid">
<div class="outer-cell mdl-cell mdl-cell--12-col mdl-shadow--2dp"><div class="mdl-grid">
<div class="header-cell mdl-cell mdl-cell--12-col"><p class="mdl-typography--title">Gemini Apps<br></p></div>
<div class="content-cell mdl-cell mdl-cell--6-col mdl-typography--body-1">Prompted&nbsp;I work at Globex &amp; my boss is Tariq.<br>Mar 4, 2025, 9:15:02&#8239;AM PKT<br></div>
<div class="content-cell mdl-cell mdl-cell--6-col mdl-typography--body-1 mdl-typography--text-right"></div>
</div></div>
<div class="outer-cell mdl-cell mdl-cell--12-col mdl-shadow--2dp"><div class="mdl-grid">
<div class="header-cell mdl-cell mdl-cell--12-col"><p class="mdl-typography--title">Gemini Apps<br></p></div>
<div class="content-cell mdl-cell mdl-cell--6-col mdl-typography--body-1">Gave feedback: Bad response<br>Mar 4, 2025, 9:16:00 AM PKT<br></div>
</div></div>
</div></body></html>"""


def zip_bytes(members: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data if isinstance(data, bytes) else data.encode())
    return buf.getvalue()


def dumps(obj) -> str:
    return json.dumps(obj)


# --- a realistic mixed export, for the reduction ratio ---------------------------

_FACTS = [
    "My wife Sara and I just moved to Lahore.",
    "My brother Ali's birthday is March 3.",
    "I work at Acme as a data engineer.",
    "My daughter Mina started school at Beaconhouse this year.",
    "I live in DHA Phase 5 near the park.",
    "My best friend Usman is getting married in Islamabad in November.",
    "I'm allergic to peanuts.",
    "My dog Rex is a 3 year old labrador.",
    "My boss Tariq wants the report every Friday.",
    "My mum Hina visits every December.",
    "Our anniversary is on 12 August.",
    "I play cricket with my cousin Bilal on Sundays.",
]

_QUESTIONS = [
    "What is the capital of Australia?",
    "Explain how a transformer model works.",
    "Give me 10 ideas for a blog post about productivity.",
    "Translate 'good morning' into Spanish, French and German.",
    "What's the difference between TCP and UDP?",
    "Summarize the plot of Hamlet in three sentences.",
    "How do I center a div in CSS?",
    "Write a haiku about autumn.",
    "Why is the sky blue?",
    "What are the health benefits of green tea?",
    "Compare Python and Rust for a CLI tool.",
    "How many calories are in a banana?",
    "Recommend some sci-fi books.",
    "What does HTTP 418 mean?",
    "How do I make sourdough starter?",
]

_CODE = (
    "Why does this fail?\n```python\nimport os\nfor f in os.listdir('.'):\n"
    "    print(f.upper())\n```\nIt says permission denied."
)

_PASTE = ("Please proofread this essay:\n" + ("The industrial revolution changed "
          "how people lived and worked, moving production from homes into "
          "factories and cities. ") * 40)


def realistic_chatgpt(n_rounds: int = 20) -> list:
    """~20 conversations x a dozen turns: mostly questions, code and pastes;
    each fact appears once, a few twice (near-duplicates), plus assistant turns."""
    convs = []
    for r in range(n_rounds):
        turns: list[tuple[str, str]] = []
        for k in range(5):
            q = _QUESTIONS[(r * 5 + k) % len(_QUESTIONS)]
            turns += [("user", q), ("assistant", "Here is a detailed answer. " * 20)]
        turns += [("user", _CODE), ("assistant", "You need sudo. My wife Sara says hi.")]
        turns += [("user", "https://example.com/some/article")]
        if r % 3 == 0:
            turns += [("user", _PASTE)]
        if r < len(_FACTS):
            turns += [("user", "Quick context: " + _FACTS[r] + " Anyway, what should I cook tonight?")]
        if r in (2, 5):  # near-duplicates of earlier facts
            turns += [("user", _FACTS[0].lower().rstrip("."))]
        convs.append(_cg_conv(f"r{r}", f"Chat {r}", turns, t0=T0 + r * 86400))
    return convs
