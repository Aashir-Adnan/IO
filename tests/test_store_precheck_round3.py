"""Statements that are stored without asking the router: explicit save cues,
first-person preferences/identity, favourites, labelled facts. Invented wordings."""
import pytest

from io_assistant.route.store_precheck import is_store_statement


@pytest.mark.parametrize("t", [
    "I'm a night owl", "I take my tea with no sugar", "I'm more of a tea person than a coffee person",
    "I prefer morning flights", "I'm 34", "I love sci-fi films", "I hate mushrooms", "I really don't like olives",
    "I used to like coriander but I don't anymore", "I'm not vegetarian anymore", "I'm allergic to penicillin",
    "i'm an early bird", "I work nights at the hospital", "I live in Leeds now", "I drink oat milk",
    "Favourite colour is teal", "my favourite band is Elbow", "Remember the receipt for the boots is in the kitchen drawer",
    "Write down that I need to call the vet about Pickle's jab", "Be a dear and remember that Gran's phone is 555 0120",
    "could you remember that my locker code is 4471?", "FYI the bins go out on Thursday", "note: gate code 1234",
    "Opening hours of the farmers market: Saturday 8 to 1", "make a note that the boiler was serviced",
    "just so you know, Raf is vegan",
    "Any chance you could pop 'buy lightbulbs' onto my to-do?", "can you add oat milk to the shopping list?",
    "would you mind putting the dentist on my to-do list", "I'm going to crush my goals, add 'run a marathon' to my list",
    "stick bin bags on the list", "could you please add eggs to my grocery list",
])
def test_stored(t):
    assert is_store_statement(t), t


@pytest.mark.parametrize("t", [
    "I'm stressed about Monday", "I'm tired", "I like it", "I love that idea", "Do I like spicy food?",
    "remember to call mum", "Remember what I said about Dan?", "what's my favourite film?",
    "I'm looking for my keys", "I've had a bad day, can you just listen", "How much is the rent?",
    "save the file to my documents folder", "https://example.com is down", "Hey: are you there?",
    "I hate this", "I'd like to book a table", "can you add up my groceries from this month?",
    "can you put the file in my documents folder",
])
def test_not_stored_by_precheck(t):
    assert not is_store_statement(t), t
