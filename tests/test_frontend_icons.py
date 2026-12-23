"""Icon-first UI: widget headings are icons with accessible names; the Hey IO
top-right pill is gone and the wake state rides on the ask-bar mic."""
import re
from pathlib import Path

F = Path(__file__).resolve().parents[1] / "frontend"
read = lambda p: (F / p).read_text(encoding="utf-8")


def test_every_widget_has_an_icon_that_exists():
    src = read("widgets/index.js")
    icons = read("vendor/icons.js")
    names = re.findall(r'icon: "(\w+)", mount', src)
    assert len(names) == 4, names
    for n in names:
        assert re.search(rf"\b{n}\b\s*[:=]", icons), n


def test_widget_headings_are_icons_with_labels():
    board = read("widgets/board.js")
    assert 'class="wcard-t" role="img"' in board and 'aria-label="${esc(def.title)}"' in board


def test_hey_io_pill_is_removed_but_state_shows_on_the_mic():
    assert "wake-chip" not in read("index.html") + read("wake.js")
    css = read("wake.css")
    assert "topbar-wake" not in css
    assert 'data-wake="listening"] .askbar-mic' in css
    assert "dataset.wake" in read("wake.js")
