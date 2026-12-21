from io_assistant.importer.names import find_candidates


def _c(*lines):
    return find_candidates([{"text": t} for t in lines])


def test_capitalised_spans_and_model_numbers():
    assert _c("My laptop is an ASUS TUF Dash F15 with a 512 GB SSD.") == ["ASUS TUF Dash F15", "512 GB SSD"]
    assert _c("I built a desktop PC with an AMD Ryzen 5 5500F and 16 GB DDR4.") == [
        "PC", "AMD Ryzen 5 5500F", "16 GB DDR4"]


def test_lists_split_and_sentence_openers_dropped():
    assert _c("I have been rejected by Ford (twice), Deloitte and Mutual of Omaha.") == [
        "Ford", "Deloitte", "Mutual of Omaha"]
    assert _c("In December 2026 I wiped Windows 11 from my laptop.") == ["Windows 11"]
    assert _c("Most of my work is private.") == []


def test_lowercase_names_after_named_or_called_and_quoted_titles():
    assert _c("I helped a friend whose Windows account is named nafay.") == ["Windows", "nafay"]
    assert _c('I built "My Destination," a hotel app.') == ["My Destination"]


def test_deduped_across_lines_first_spelling_wins():
    assert _c("I live in Westland.", "I moved to westland, then Westland again.") == ["Westland"]


def test_same_input_same_output():
    lines = ["I made address labels for Mehnaz Afzal with a Canton, Michigan address."]
    assert _c(*lines) == _c(*lines) == ["Mehnaz Afzal", "Canton", "Michigan"]
