"""Capability table: things IO can't do get an honest reply; look-alike notes
and shopping items still store. Invented wordings."""
import pytest

from io_assistant.route.guards import cannot
from io_assistant.route.reminder import is_reminder_request


@pytest.mark.parametrize("t", [
    "Post on Instagram that I'm at the beach", "share this on facebook", "tweet that the match was great",
    "Cancel my Netflix subscription for me", "renew my gym membership", "unsubscribe me from the newsletter plan",
    "Buy 10 shares of Tesla", "sell my bitcoin", "buy some ethereum", "order new trainers online",
    "add the blender to my amazon basket", "purchase a new phone case",
    "Wake me up with music at 6", "Set an alarm for 6am", "Start a 10 minute timer", "set a timer for pasta",
    "Take a photo", "Scan this QR code", "Print my boarding pass", "Set the TV to channel 4",
    "Check into my flight now", "Message the family group that dinner is at 7",
    "Text Sam that I'm running late", "whatsapp mum saying I landed at 3",
    "Add a world clock for Mumbai", "show me a clock for Tokyo", "set up a time zone for Sydney",
])
def test_cannot(t):
    c = cannot(t, reminder=is_reminder_request(t))
    assert c is not None, t
    assert "can't" in c.reply


@pytest.mark.parametrize("t", [
    "buy eggs", "Buy milk and bread", "I need to buy a new phone case", "remind me to buy shares in March",
    "remind me to cancel Netflix before the trial ends", "My Netflix subscription renews on the 3rd",
    "remind me to call mum", "Remind me to post the parcel", "post the letter tomorrow",
    "I took a photo of the receipt", "the printer is out of ink", "Text Sam tomorrow about the keys",
    "remind me to set an alarm tonight", "I bought 10 shares of Tesla yesterday",
])
def test_still_ok(t):
    assert cannot(t, reminder=is_reminder_request(t)) is None, t
