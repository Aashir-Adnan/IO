"""Deterministic store routing for plain first-person facts the router misfiles
(possession/location, birthdays/dates)."""
import pytest

from io_assistant.route.store_precheck import is_store_statement


@pytest.mark.parametrize("text", [
    "My passport is in the top drawer",
    "my keys are on the hook by the door",
    "Our spare key is under the mat.",
    "My car is parked at the airport",
    "Maya's birthday is March 3rd",
    "Maya's birthday is on the 3rd of March",
    "My mum's birthday is June 5",
    "Ali's anniversary is next Friday",
    "My dentist appointment is on Tuesday",
    "The wifi password is in my notebook",
])
def test_statements_route_to_store(text):
    assert is_store_statement(text)


@pytest.mark.parametrize("text", [
    "Where is my passport?",
    "is my passport in the top drawer",
    "When is Maya's birthday?",
    "What does my lease say about pets?",
    "My lease is in the Documents folder",
    "My notes are in ~/work/notes",
    "Find the Granjur invoice",
    "Remind me to call Sam",
    "My passport is expired",
    "Hello there",
    "",
])
def test_other_messages_do_not(text):
    assert not is_store_statement(text)
