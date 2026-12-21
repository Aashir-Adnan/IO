from __future__ import annotations

from datetime import datetime, timezone

from io_assistant.importer.batching import make_batches
from io_assistant.importer.parsers import Conversation, Export, Turn, _parse_chatgpt
from io_assistant.importer.prefilter import is_personal, reduce_export
from tests.importer_fixtures import realistic_chatgpt

AT = datetime(2025, 1, 1, tzinfo=timezone.utc)


def _exp(*texts, att=False):
    return Export("claude", [Conversation("c", "t", [Turn(t, AT, att) for t in texts])], len(texts), len(texts))


def test_personal_patterns():
    yes = [
        "My wife Sara is a nurse.", "I live in Lahore.", "my birthday is June 9",
        "I work at Acme.", "Sara, my sister, is visiting.", "I'm a data engineer.",
        "I'm allergic to peanuts.", "Our son Adam turns five next week.",
        "I grew up in Karachi.", "I'm 34 years old.", "My dog Rex is a labrador.",
        "We got married in 2019.", "I moved to Berlin last year.",
        "My favourite food is biryani.",
    ]
    no = [
        "What is the capital of Australia?", "Explain transformers.",
        "Write a haiku about autumn.", "How do I center a div?",
        "The industrial revolution changed how people lived.",
        "Is my code correct?", "Can you fix my function?",
    ]
    for s in yes:
        assert is_personal(s), s
    for s in no:
        assert not is_personal(s), s


def test_drops_code_urls_pastes_and_keeps_fact_sentence():
    exp = _exp(
        "Fix this\n```py\nmy_wife = 1  # my wife\n```",
        "https://example.com/x",
        "Proofread: " + "I live in a world of words. " * 80,
        "Quick context: I live in Lahore with my wife Sara. What should I cook?",
    )
    r = reduce_export(exp)
    assert [c.text for c in r.candidates] == ["Quick context: I live in Lahore with my wife Sara."]
    assert r.stats["dropped_code"] == 1
    assert r.stats["dropped_url"] == 1
    assert r.stats["dropped_paste"] == 1


def test_code_removed_but_prose_kept():
    exp = _exp("My boss Tariq asked me to fix this:\n```\nx = 1\n```")
    assert [c.text for c in reduce_export(exp).candidates] == ["My boss Tariq asked me to fix this:"]


def test_attachment_messages_skip_the_pasted_part_only():
    exp = _exp("My wife Sara wrote this, thoughts?", att=True)
    assert len(reduce_export(exp).candidates) == 1


def test_near_duplicates_dropped():
    exp = _exp("My wife Sara and I moved to Lahore.", "my wife sara and i moved to lahore",
               "My wife, Sara, and I moved to Lahore!!")
    r = reduce_export(exp)
    assert len(r.candidates) == 1 and r.stats["dropped_duplicate"] == 2


def test_quoted_lines_dropped():
    exp = _exp("> My wife said this in the email\nWhat does it mean?")
    assert reduce_export(exp).candidates == []


def test_candidate_carries_time():
    c = reduce_export(_exp("I live in Lahore.")).candidates[0]
    assert c.at == AT


def test_batches_pack_under_cap():
    exp = _exp(*[f"My friend Person{i} lives in City{i}." for i in range(40)])
    cands = reduce_export(exp).candidates
    batches = make_batches(cands, max_chars=400, max_lines=12)
    assert sum(len(b.lines) for b in batches) == 40
    for b in batches:
        assert len(b.text) <= 400 and len(b.lines) <= 12
    assert batches[0].text.startswith("- My friend Person0")


def test_realistic_reduction():
    exp = _parse_chatgpt(realistic_chatgpt())
    r = reduce_export(exp)
    batches = make_batches(r.candidates)
    # every planted fact survives, little else does
    texts = " ".join(c.text for c in r.candidates)
    for needle in ("Sara", "Ali", "Acme", "Mina", "DHA", "Usman", "peanuts",
                   "Rex", "Tariq", "Hina", "anniversary", "Bilal"):
        assert needle in texts, needle
    assert r.stats["user_messages"] >= 150
    assert len(r.candidates) <= 15
    assert len(batches) == 1
    assert r.stats["user_chars"] / max(1, r.stats["kept_chars"]) > 50


def test_pasted_summary_keeps_every_fact_line():
    from io_assistant.importer.parsers import parse_text
    text = """# About me
## Work
- I work at S3 as a software engineer.
- I'm learning Rust in my spare time.
1. Prefers concise answers.
* My sister is Sara.
- https://example.com
- I work at S3 as a software engineer.
"""
    exp = parse_text(text)
    assert exp.service == "paste"
    r = reduce_export(exp)
    assert [c.text for c in r.candidates] == [
        "I work at S3 as a software engineer.",
        "I'm learning Rust in my spare time.",
        "Prefers concise answers.",
        "My sister is Sara.",
    ]
    assert r.stats["dropped_duplicate"] == 1


def test_pasted_answer_in_a_code_fence_is_unwrapped():
    from io_assistant.importer.parsers import parse_text
    exp = parse_text("Here you go:\n```text\n- My dog is Rex.\n- I live in Lahore.\n```\n")
    assert [t.text for t in exp.conversations[0].turns] == ["My dog is Rex.", "I live in Lahore."]


def test_pasted_summary_keeps_urls():
    from io_assistant.importer.parsers import parse_text
    r = reduce_export(parse_text("My portfolio is at https://example.dev/.\n- https://only.example/x"))
    assert [c.text for c in r.candidates] == ["My portfolio is at https://example.dev/."]
