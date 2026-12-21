"""scripts/searxng/settings.yml: the wikipedia / wikidata / openstreetmap
engines refuse to load without general.contact_url, and `false` is not
accepted. It must be a non-identifying, local placeholder."""
from pathlib import Path

import yaml

SETTINGS = Path(__file__).resolve().parents[1] / "scripts" / "searxng" / "settings.yml"


def test_contact_url_is_a_local_placeholder():
    general = yaml.safe_load(SETTINGS.read_text())["general"]
    url = general["contact_url"]
    assert isinstance(url, str) and url.startswith("http")
    assert "localhost" in url or "127.0.0.1" in url
    assert "@" not in url and "mailto" not in url
