"""First-person plans/events are stores, and a tag question ("okay?",
"right?") never turns a statement into a recall (live bug 2026-12-24:
"I'm running over to a niece for dinner with the family. Okay?" was answered
from memory with improvised advice)."""
import pytest

from io_assistant.route.store_precheck import is_store_statement, strip_tag


@pytest.mark.parametrize("text", [
    # the user's sentence, then variants (tag / no tag / voice, I'm / we're)
    "I'm running over to a niece for dinner with the family. Okay?",
    "I'm running over to a niece for dinner with the family",
    "im running over to Priya's for dinner with the family okay",
    "We're running over to Dan's for dinner, okay?",
    "I'm heading to the dentist at 3, alright?",
    "heading to Mum's for lunch",
    "Off to the dentist",
    "off to the gym, back by 6 yeah?",
    "I'm off to Lisbon on Friday",
    "We're having lunch at noon with Sam, right?",
    "we are having dinner with the Okafors on Saturday",
    "I'll be at the gym till 6",
    "I'll be at the gym till 6, ok?",
    "we'll be in Paris from the 3rd to the 9th",
    "Meeting Sam tomorrow at the cafe",
    "I'm meeting Sam tomorrow, you know?",
    "I'm picking up the kids at 3",
    "picking up the dry cleaning after work",
    "Dropping off the car at the garage tomorrow morning",
    "I'm going to the cinema with Lena tonight, sound good?",
    "we're going to Rome next month",
    "I'm gonna visit Gran on Sunday",
    "I'm going to see the dentist on Monday okay",
    "We're flying to Lagos on the 12th",
    "I'm driving up to Leeds this weekend",
    "I have the board meeting at 9",
    "we've got dinner with the Smiths on Friday",
    "Just popping round to Dan's",
    "So I'm seeing my sister on Thursday",
    "Okay I'm grabbing coffee with Mo at 11",
    "I'm catching the 7:15 train tomorrow, right?",
    "I'll pick up the cake on Saturday",
])
def test_first_person_plans_are_stores(text):
    assert is_store_statement(text), text


@pytest.mark.parametrize("text", [
    "What time is my dinner?",
    "Am I free tonight?",
    "Are we having dinner with Dan tonight?",
    "Where am I having lunch?",
    "When am I meeting Sam?",
    "who am I seeing on Thursday",
    "Did I go to the dentist last week?",
    "Do I have the board meeting at 9?",
    "Is there anything on tomorrow?",
    "any plans tonight?",
    "am I meeting Sam tomorrow",
    "Can you tell me where I'm having lunch",
    "I'm wondering where I'm having lunch",
    "I'm looking for my keys",
    "I'm trying to remember when Dan's birthday is",
    "I'm thinking about going to Rome",
    "I'm having trouble with the printer",
    "I'm having a rough day",
    "Okay?",
    "right?",
    "I'll see",
    "we'll see",
    "I'll let you know",
    "I'm going to the Downloads folder",
    "I have a question about my lease",
    "I'm meeting Sam tomorrow, am I?",
])
def test_questions_and_non_plans_are_not(text):
    assert not is_store_statement(text), text


@pytest.mark.parametrize("text,want", [
    ("I'm off to the gym. Okay?", "I'm off to the gym."),
    ("I'm off to the gym, okay?", "I'm off to the gym"),
    ("im off to the gym ok", "im off to the gym"),
    ("Dan's birthday is May 3, right?", "Dan's birthday is May 3"),
    ("we're late yeah?", "we're late"),
    ("off to bed, alright?", "off to bed"),
    ("lunch at noon sounds good?", "lunch at noon"),
    ("I'm out tonight, you know?", "I'm out tonight"),
    ("Okay?", "Okay?"),                       # nothing left: not a tag
    ("Is that okay?", "Is that okay?"),
    ("Are you okay?", "Are you okay?"),
    ("Is the 3pm slot ok?", "Is the 3pm slot ok?"),
    ("what's on today, right?", "what's on today, right?"),   # a real question stays
])
def test_strip_tag(text, want):
    assert strip_tag(text) == want
