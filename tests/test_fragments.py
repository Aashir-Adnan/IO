"""Token-class fragments: one question, never a stored stub. Invented wordings."""
import pytest

from io_assistant.route.guards import fragment, is_stub_title


@pytest.mark.parametrize("t", ["Put it on Friday", "Can you check on it?", "Change that to 5pm", "move it to tomorrow",
                               "do the usual", "same again please", "send it to him", "Delete it", "book that for Monday",
                               "fix it tonight", "can you sort that out"])
def test_dangling_reference_asks(t):
    r = fragment(t, has_history=False)
    assert r and r.startswith("ask:"), (t, r)


@pytest.mark.parametrize("t", ["Put it on Friday", "Change that to 5pm", "do the usual"])
def test_with_history_it_is_a_follow_up(t):
    assert fragment(t, has_history=True) is None


@pytest.mark.parametrize("t", ["Remind me tomorrow", "remind me at 5", "set a reminder for Monday",
                               "ping me later", "remind me next week please"])
def test_reminder_with_no_content_asks(t):
    assert fragment(t, has_history=True) == "ask:What should I remind you about?"


@pytest.mark.parametrize("t", ["milk", "dentist", "birthdays", "Dan", "passport", "car keys"])
def test_bare_noun(t):
    assert fragment(t, has_history=False) == "noun"


@pytest.mark.parametrize("t", ["Remind me to call Dan tomorrow", "Put the bins out on Friday", "buy milk",
                               "What's on my list?", "Dan?", "call mum", "Where are my keys?", "Move the plumber to Tuesday"])
def test_real_requests_pass(t):
    assert fragment(t, has_history=False) is None


@pytest.mark.parametrize("title", ["remind me", "Remind me", "call", "that", "Noted", "it", "do it tomorrow", "ok",
                                   "", "...", "make it", "remember that", "set it for 5", "note it"])
def test_stub_titles(title):
    assert is_stub_title(title)


@pytest.mark.parametrize("title", ["call mom", "send Mom the recipe", "buy milk", "dentist", "Call the plumber",
                                   "check email", "Check email every weekday", "read email", "email the landlord",
                                   "check it tonight", "엄마한테 전화하기", "позвонить маме", "pay it"])
def test_real_titles(title):
    assert not is_stub_title(title)


@pytest.mark.parametrize("t,word", [("Add a birthday", "birthday"), ("add an appointment", "appointment"),
                                    ("create a new task", "task"), ("make a note", "note"), ("add a contact", "add"),
                                    ("new event", "event"), ("set a deadline", "deadline")])
def test_empty_record_noun_asks(t, word):
    r = fragment(t, has_history=False)
    assert r and r.startswith("ask:") and word.lower() in r.lower(), (t, r)


@pytest.mark.parametrize("t", ["Add Ilse's birthday on May 30", "add a dentist appointment on Friday",
                               "make a note that the boiler was serviced", "create a task to call Dan"])
def test_filled_record_noun_passes(t):
    assert fragment(t, has_history=False) is None


@pytest.mark.parametrize("t", ["Which Dan handles the budget?", "which Dan lives in Leeds", "What Dan was at the party?",
                               "how many Dans do I know?", "Do both Dans like curry?", "which of my Dans is older?"])
def test_which_name_question_is_not_ambiguous(t):
    from io_assistant.route.guards import ambiguous_first_name
    assert ambiguous_first_name(t, ["Dan Okafor", "Dan Reyes"]) is None


@pytest.mark.parametrize("t", ["Where does Dan live?", "remind me to call Dan", "Dan's birthday"])
def test_first_name_still_ambiguous(t):
    from io_assistant.route.guards import ambiguous_first_name
    assert ambiguous_first_name(t, ["Dan Okafor", "Dan Reyes"])


@pytest.mark.parametrize("t", ["Don't forget, no wait, forget it, don't remind me", "Remind me to call Dan, actually never mind",
                               "add eggs to the list... scratch that", "Note that the gate code is 4471 - no, forget it",
                               "Book the dentist, wait, don't bother", "remind me tomorrow to water plants. never mind that"])
def test_retracted(t):
    from io_assistant.route.guards import retracted
    assert retracted(t)


@pytest.mark.parametrize("t", ["never mind", "forget it", "Remind me to forget about work on Friday",
                               "I told her to forget it", "Remind me to call Dan, don't forget the cake",
                               "Never mind the weather, what's on today?"])
def test_not_retracted(t):
    from io_assistant.route.guards import retracted
    assert not retracted(t)


def test_bare_noun_with_history_is_a_follow_up():
    assert fragment("Dan Okafor", has_history=True) is None
