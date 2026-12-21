"""The launch screen is handed to pywebview as an html= string, so it cannot
load /app/ fonts by URL. It must still use IO's bundled font, inlined, and
never a system font or a network fetch (local-first)."""
from __future__ import annotations

import re

from io_assistant.service.runner import waiting_html


def test_launch_screen_inlines_bundled_sora():
    html = waiting_html()
    assert re.search(
        r'@font-face\{font-family:"Sora";[^}]*src:url\("data:font/ttf;base64,[A-Za-z0-9+/=]{1000,}"\)',
        html,
    )


def test_launch_screen_text_uses_sora_first_and_fetches_nothing():
    html = waiting_html()
    body_rule = re.search(r"html,body\{[^}]*\}", html).group(0)
    assert 'font:300 14px/1.5 "Sora"' in body_rule
    style = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
    assert "Inter" not in style and "system-ui" not in style
    assert "http://" not in html and "https://" not in html


def test_launch_screen_stays_under_qt_sethtml_limit():
    # QWebEnginePage::setHtml refuses content over 2 MB
    assert len(waiting_html().encode()) < 1_500_000
