"""The reminder-request grammar: verb + me / a reminder, new wordings."""
import pytest

from io_assistant.route.reminder import is_reminder_request


@pytest.mark.parametrize("t", [
    "Alert me Tuesday about the gas bill", "ping me at 5 to stretch", "Nudge me tomorrow to call the bank",
    "notify me on Friday that the parcel arrives", "Can I get a reminder for the 30th at 4pm: parents' evening",
    "Set a reminder for Saturday: collect the dry cleaning", "could you set me a reminder to water the plants",
    "Create a reminder for Monday to book the MOT", "give me a reminder tonight to lock the shed",
    "Make a reminder: dentist on the 3rd", "please add a reminder that the bins go out Thursday",
    "can i have a reminder tomorrow morning to take the bins out", "Remind me to call mum",
    "prompt me in an hour to check the oven", "schedule a reminder for next week to renew the passport",
])
def test_reminder_requests(t):
    assert is_reminder_request(t)


@pytest.mark.parametrize("t", [
    "Remind me what I said about Dan", "What reminders do I have?", "Delete the reminder about the bins",
    "I set a reminder yesterday", "The alert went off", "Ping pong on Tuesday with Raf",
    "Who reminded me about the dentist?",
])
def test_not_reminder_requests(t):
    assert not is_reminder_request(t)
