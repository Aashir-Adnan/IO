"""A recall answer that found nothing says so plainly: the phrasing model's
improvised advice after "I don't have ..." is dropped in Python, and a reply
that is only that non-answer counts as nothing used."""
import pytest

from io_assistant.query.respond import trim_non_answer


@pytest.mark.parametrize("text", [
    "I don't have information about your schedule. Make sure to let someone know you're leaving.",
    "I don't have information on your council tax payment. Check your council's website or account portal directly.",
    "I don't have the rows to check your grocery list. You'll need to count the items yourself.",
    "I don't have information about morning flights preferences.",
    "I don't see anything about that.",
    "I couldn't find anything on the dentist. You may want to call them.",
    "There is no information about Dan's flight. Try checking the airline's app.",
    "There's nothing about that in your notes.",
    "No information about the plumber. Consider asking a neighbour.",
    "The rows do not mention a dinner. Please let me know more.",
    "I do not have any record of that. You can add it any time.",
    "Nothing about the gym yet.",
    "I don't know anything about your plans tonight. Have fun!",
    "I can't find a record of the meeting. Be sure to check your calendar.",
    "Sorry, I don't have that. Contact the venue directly.",
])
def test_pure_non_answers_become_empty(text):
    assert trim_non_answer(text) == ""


@pytest.mark.parametrize("text,want", [
    ("I don't see a dentist appointment. Your last checkup was on May 3.",
     "I don't see a dentist appointment. Your last checkup was on May 3."),
    ("I don't have Dan's phone number, but his email is dan@example.com.",
     "I don't have Dan's phone number, but his email is dan@example.com."),
    ("I don't have a time for it. The dinner is at Priya's on Friday. Check with her for the time.",
     "I don't have a time for it. The dinner is at Priya's on Friday."),
    ("Your passport is in the top drawer.", "Your passport is in the top drawer."),
    ("Dan's birthday is March 3. Make sure to get him a card!",
     "Dan's birthday is March 3. Make sure to get him a card!"),
    ("- milk\n- eggs", "- milk\n- eggs"),
    ("There are 3 items on your list.", "There are 3 items on your list."),
    ("No, you haven't paid it yet.", "No, you haven't paid it yet."),
    ("Nothing is due tomorrow except the bins.", "Nothing is due tomorrow except the bins."),
])
def test_answers_with_content_keep_it(text, want):
    assert trim_non_answer(text) == want
