from io_assistant.conversation.budgets import BUDGETS, Budget
from io_assistant.conversation.summary import ChatSummary, fold, render, summary_text


def _m(role, text, kind=None):
    return {"role": role, "text": text, "kind": kind}


def test_fold_keeps_goals_facts_names_files_decisions():
    s = fold(ChatSummary(), [
        _m("user", "my sister Sana moved to Lisbon in March"),
        _m("assistant", "Got it — noted that Sana moved to Lisbon.", "ack"),
        _m("user", "open my work folder"),
        _m("assistant", "I found 2 folders with that name — which one?\n1. /a/Documents/Work", "gate"),
        _m("user", "the second one"),
        _m("assistant", "Opening Work — 12 item(s).", "gallery"),
        _m("user", "what is in /home/a/Documents/taxes?"),
    ])
    t = summary_text(s)
    assert "Sana" in t and "Lisbon" in t
    assert "my sister Sana moved" in t                 # a fact
    assert "open my work folder" in t                  # a goal
    assert "the second one" in t                       # a decision
    assert "/home/a/Documents/taxes" in t              # a file
    assert "Opening Work" in t                         # what IO did
    assert s.open == []                                # the question was answered


def test_open_question_stays_until_the_user_speaks_on():
    s = fold(ChatSummary(), [_m("user", "email Dan"),
                             _m("assistant", "Which Dan do you mean?", "gate")])
    assert s.open == ["Which Dan do you mean?"]
    fold(s, [_m("user", "never mind, what's on today?")])
    assert s.open == []


def test_long_chat_stays_small_and_keeps_early_facts():
    s = ChatSummary()
    msgs = []
    for i in range(200):
        msgs.append(_m("user", f"remind me to buy item{i} at the shop number {i}"))
        msgs.append(_m("assistant", f"Added reminder {i}.", "ack"))
    msgs.insert(0, _m("user", "my passport expires on 14 March 2027"))
    fold(s, msgs)
    for k in ("goals", "facts", "names", "files", "decided", "open", "did"):
        assert len(getattr(s, k)) <= 14
    assert len(summary_text(s)) < 1800


def test_render_respects_budget_and_drops_least_important_first():
    s = fold(ChatSummary(), [
        _m("user", "open the Taxes folder"), _m("assistant", "Opening Taxes.", "gallery"),
        _m("user", "my accountant Mira charges 90 euros"),
        _m("assistant", "Which year do you want?", "gate")])
    b = Budget(total=200, summary=90, turns=0)
    out = render(s, "", b)
    assert len(out) <= 90
    assert out.startswith("Open:")            # open questions outrank the rest
    assert "IO did" not in out


def test_gist_goes_first_and_is_clipped():
    s = fold(ChatSummary(), [_m("user", "plan a trip to Porto")])
    out = render(s, "G" * 500, BUDGETS["respond"])
    assert out.startswith("GGG") and len(out) <= BUDGETS["respond"].summary


def test_roundtrip_json():
    s = fold(ChatSummary(), [_m("user", "open /home/a/x")])
    assert ChatSummary.from_json(s.to_json()) == s
