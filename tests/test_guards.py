"""Round 2 guards (route/guards.py, resolve/typos.py): pure, no DB, no model.
Table-driven: the failing golden prompts, near variants, and the phrasings that
must keep working (genuine requests, follow-ups, notes to self)."""
import pytest

from io_assistant.resolve.typos import fix_typos
from io_assistant.route import guards as g

# --------------------------------------------------------------------- clarify
ASKS = [
    "Remind me", "remind me.", "Please remind me", "Can you remind me?", "Set a reminder", "Add a task",
    "Don't let me forget", "Add it to the list", "Add that to my list", "Put it on the shopping list",
    "Add to my grocery list", "Add something to the list", "Call him tomorrow", "Text her later",
    "Tell them I'm late", "Remind him on Monday", "When is it?", "Where's that?", "what is it", "When is that",
    "Who is she?", "Open the folder", "Show me the file", "Open it", "Delete the document", "Open that",
    "Make a note", "Remember this", "Send that to her",
]
PASSES = [
    "Remind me to call the plumber", "Remind me tomorrow", "Add milk to the list", "Add eggs to my shopping list",
    "Call Dan tomorrow", "Call the plumber", "When is Dan's birthday?", "Where is my passport?",
    "Open my Downloads folder", "Open the Work folder", "Show me the budget file", "What is it like in Leeds?",
    "Who is Priya?", "Remember my locker code is 4471", "Set a reminder for Friday at 3",
    "Add a task: renew passport", "Note that the wifi password is on the fridge", "What's on my list?",
    "Hello", "Thanks",
]


@pytest.mark.parametrize("text", ASKS)
def test_unclear_asks_one_short_question(text):
    c = g.clarify(text)
    assert c is not None and c.question.endswith("?") and len(c.question.split()) <= 12


@pytest.mark.parametrize("text", PASSES)
def test_specific_requests_pass(text):
    assert g.clarify(text) is None


@pytest.mark.parametrize("text", ["Add it to the list", "When is it?", "Open it", "What is that", "Remember this"])
def test_dangling_reference_is_fine_with_a_conversation(text):
    assert g.clarify(text, has_history=True) is None


@pytest.mark.parametrize("text", ["Remind me", "Add to the list", "Set a reminder"])
def test_missing_content_is_unclear_even_with_a_conversation(text):
    assert g.clarify(text, has_history=True) is not None


def test_person_pronoun_with_a_known_person_in_context_is_not_asked():
    assert g.clarify("Call him tomorrow", has_history=True, has_person=True) is None
    assert g.clarify("Call him tomorrow", has_history=True, has_person=False) is None  # model has the context
    assert g.clarify("Call him tomorrow") is not None


def test_send_that_asks_what_and_to_whom():
    assert g.clarify("Send that to her").question == "What should I send, and to whom?"


# ------------------------------------------------------------------ pronoun fill
@pytest.mark.parametrize("text,out", [
    ("when's my appointment with her?", "when's my appointment with Priya Nair?"),
    ("what is her birthday", "what is Priya Nair's birthday"),
    ("call him tomorrow", "call Priya Nair tomorrow"),
    ("tell her tomorrow", "tell Priya Nair tomorrow"),
    ("his number?", "Priya Nair's number?"),
])
def test_fill_pronoun(text, out):
    assert g.fill_pronoun(text, "Priya Nair") == out


# ---------------------------------------------------------------------- cannot
CANNOT = [
    ("Turn off the living room lights", False), ("turn the lights off", False), ("Switch on the TV", False),
    ("Dim the lights", False), ("Lock the front door", False), ("Set the thermostat to 21", False),
    ("Turn the volume down", False), ("Can you turn off the heating?", False),
    ("Text Dan that I'm on my way", True), ("text mum I'll be late", True), ("WhatsApp Sara the address", True),
    ("Send a text to Dan", True), ("Send a WhatsApp message to Sara", True), ("Please text Dan", True),
    ("Call my mom for me", True), ("Phone the dentist now", True), ("Can you call the bank?", True),
    ("Make a phone call", True),
    ("Pay my electricity bill online", True), ("Pay the rent now", True), ("Transfer $50 to Sam", True),
    ("Send money to Dan", True), ("pay my phone bill for me", True),
    ("Order me a pizza", True), ("Order a pizza", True), ("Get me a coffee", True), ("Call me an Uber", True),
    ("Order a taxi", True), ("Order batteries online", True),
    ("Book me a flight to Lisbon next month", True), ("Book a table for Friday at 8", True),
    ("Reserve a table for two", True), ("Book a hotel in Rome", True), ("Book train tickets to Leeds", True),
    ("Play some jazz", False), ("Play my workout playlist", False), ("Put on some music", False),
    ("Pause the music", False), ("Play a podcast", False),
]
KEEPS = [
    "Remind me to text Dan", "Remind me to call mom for me", "Text Dan tomorrow", "Call Dan", "Call the plumber tomorrow",
    "Pay the electricity bill", "Pay rent on Friday", "Pay my phone bill by Friday", "Buy milk", "Book a haircut",
    "Book the car in for a service", "I need to book a flight", "Play chess with Sam on Friday", "Order batteries",
    "How do I turn off my computer at 11pm?", "How do I play mp3 files on Linux?", "Message from the bank says hi",
    "Don't forget to text Dan", "Text me the address", "What's the capital of Peru?", "Note that I paid the bill online",
    "I turned off the lights", "Dan texted me", "Add milk to the list", "Where is my passport?",
]


@pytest.mark.parametrize("text,offers", CANNOT)
def test_cannot_says_so_and_offers_only_what_makes_sense(text, offers):
    c = g.cannot(text)
    assert c is not None, text
    assert c.reply.startswith("I can't")
    assert (c.offer is not None) == offers
    if offers:
        assert c.offer.startswith("Remind me to ")


@pytest.mark.parametrize("text", KEEPS)
def test_requests_io_can_serve_are_not_refused(text):
    assert g.cannot(text) is None


def test_a_reminder_request_is_never_refused():
    assert g.cannot("Order me a pizza", reminder=True) is None


@pytest.mark.parametrize("text,offer", [
    ("Text Dan that I'm on my way", "Remind me to text Dan that I'm on my way"),
    ("Order me a pizza", "Remind me to order a pizza"),
    ("Pay my electricity bill online", "Remind me to pay my electricity bill"),
    ("Could you please call my mom for me?", "Remind me to call my mom"),
])
def test_offer_is_the_request_as_a_reminder(text, offer):
    assert g.cannot(text).offer == offer


# ----------------------------------------------------------------------- habit
def test_habit_offer():
    t = ("My therapist said I should write down three good things each day, "
         "can you help me keep that up")
    assert g.habit(t) == ("every day", "write down three good things")
    assert g.habit("I should drink water every morning, help me stick to it") == ("every morning", "drink water")


@pytest.mark.parametrize("text", [
    "I should write down three good things each day", "How do I drink more water every day?",
    "Remind me to stretch every morning", "Can you help me find my keys?"])
def test_habit_needs_both_a_cadence_and_a_request_for_help(text):
    assert g.habit(text) is None


# ------------------------------------------------------------------------ edit
@pytest.mark.parametrize("text,kind,phrase", [
    ("make that Friday", "when", "Friday"), ("Make it Friday please", "when", "Friday please"),
    ("change that to tomorrow", "when", "tomorrow"), ("move it to next week", "when", "next week"),
    ("actually 5pm", "when", "5pm"), ("Actually, make it Monday", "when", "Monday"),
    ("no, that's for Friday", "when", "Friday"), ("push it to Thursday", "when", "Thursday"),
    ("Scratch that last one", "drop", ""), ("scratch that", "drop", ""), ("never mind, undo that", "drop", ""),
    ("undo that", "drop", ""), ("forget it", "drop", ""), ("delete the last one", "drop", ""),
])
def test_edits_of_the_last_record(text, kind, phrase):
    e = g.parse_edit(text)
    assert e is not None and e.kind == kind and e.phrase == phrase


@pytest.mark.parametrize("text", [
    "Remind me to call the bank", "Cancel the dentist", "Scratch milk off the list", "Delete my account notes",
    "Make a note", "I'll make that Friday", "What is that?", "Never mind the dentist",
    "Forget the milk", "Move the meeting"])
def test_ordinary_requests_are_not_edits(text):
    assert g.parse_edit(text) is None


# ---------------------------------------------------------------- same first name
NAMES = ["Sara Khan", "Dan Okafor", "Dan Reyes", "Priya Nair"]


@pytest.mark.parametrize("text", ["When is Dan's birthday?", "Remind me to call Dan tomorrow",
                                  "dan owes me lunch", "Tell me about Dan"])
def test_two_dans_are_asked_about(text):
    assert g.ambiguous_first_name(text, NAMES) == ("Dan", ["Dan Okafor", "Dan Reyes"])


@pytest.mark.parametrize("text", ["When is Dan Okafor's birthday?", "Call Dan Reyes", "I met a guy called Dan",
                                  "When is Sara's birthday?", "Who is Priya?", "Hello", "Dandelion tea"])
def test_names_that_are_clear_are_not_asked_about(text):
    assert g.ambiguous_first_name(text, NAMES) is None


def test_one_dan_is_never_ambiguous():
    assert g.ambiguous_first_name("When is Dan's birthday?", ["Dan Okafor", "Sara Khan"]) is None


# ----------------------------------------------------------------------- typos
@pytest.mark.parametrize("text,out", [
    ("remnid me to cal the plummer tomorow", "remind me to cal the plummer tomorrow"),
    ("remidn me wednsday", "remind me wednesday"), ("tomorow morning", "tomorrow morning"),
    ("on firday", "on friday"), ("on tue", "on tue"),   # short words are left alone
    ("remind me to call mom tomorrow", "remind me to call mom tomorrow"),
    ("see the marsh on Monday", "see the marsh on Monday"), ("I bought a calendar", "I bought a calendar"),
    ("evenig walk", "evening walk"), ("in December", "in December"), ("by Thursday", "by Thursday"),
    ("Septembre", "Septembre"),
])
def test_fix_typos(text, out):
    assert fix_typos(text) == out
