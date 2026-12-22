import datetime as dt

import pytest

from io_assistant.config import FacesConfig
from io_assistant.db import models as m
from io_assistant.faces import query, store
from io_assistant.faces.engine import Analysis
from tests.conftest import requires_db
from tests.faces_helpers import face, identity, node, sample

CFG = FacesConfig()


@pytest.mark.parametrize("text,mode,who", [
    ("show me photos of Areeba", "show", ["Areeba"]),
    ("Show me all the pictures of Dan Smith", "show", ["Dan Smith"]),
    ("photos of Maya", "show", ["Maya"]),
    ("pull up photos with Areeba and Dan", "show", ["Areeba", "Dan"]),
    ("how many photos do I have of Dan", "count", ["Dan"]),
    ("How many pictures are there of Maya?", "count", ["Maya"]),
    ("when was the last photo of Maya", "last", ["Maya"]),
    ("when was the most recent picture of Maya?", "last", ["Maya"]),
    ("when did I last take a photo with Dan", "last", ["Dan"]),
])
def test_parse(text, mode, who):
    q = query.parse(text)
    assert q and q.mode == mode and q.who == who


@pytest.mark.parametrize("text", [
    "what's the weather", "photos", "remind me to call Dan", "show me my passport",
    "how many tasks do I have", "I took photos of the beach yesterday and then I went home to cook dinner for everyone"])
def test_parse_ignores_other_questions(text):
    assert query.parse(text) is None


@requires_db
class TestAnswers:
    @pytest.fixture(autouse=True)
    def seed(self, db, tmp_path):
        self.db = db
        crops = tmp_path / "c"
        store.set_enabled(db, True)
        store.add_folder(db, "/photos")
        a, b = identity(1), identity(2)
        self.nodes = {}
        for name, who, day in (("a1", [a], 1), ("a2", [a], 5), ("ab", [a, b], 9), ("b1", [b], 3)):
            n = node(db, f"/photos/{name}.jpg")
            n.captured_at = dt.datetime(2026, 3, day, tzinfo=dt.timezone.utc)
            self.nodes[name] = n
            store.ingest_file(db, n, Analysis(faces=[face(sample(x, hash(name) % 997 + i)) for i, x in enumerate(who)]),
                              CFG, crops)
        outside = node(db, "/elsewhere/z.jpg")
        outside.captured_at = dt.datetime(2026, 4, 1, tzinfo=dt.timezone.utc)
        store.ingest_file(db, outside, Analysis(faces=[face(sample(a, 77))]), CFG, crops)
        ga = db.get(m.Face, db.query(m.Face).filter_by(file_id=self.nodes["a1"].id).one().id).cluster_id
        gb = db.query(m.Face).filter_by(file_id=self.nodes["b1"].id).one().cluster_id
        self.ga, self.gb = ga, gb

    def _name(self, who="Areeba Khan", cid=None):
        store.name_cluster(self.db, cid or self.ga, new_name=who)

    def test_unnamed_groups_are_never_answered(self):
        assert query.answer(self.db, query.parse("photos of Areeba")) is None

    def test_show_count_last(self):
        self._name()
        r = query.answer(self.db, query.parse("photos of Areeba"))
        assert [n.path for n in r.nodes] == ["/photos/ab.jpg", "/photos/a2.jpg", "/photos/a1.jpg"]  # newest first
        assert r.text == "3 photos with Areeba Khan"
        c = query.answer(self.db, query.parse("how many photos do I have of Areeba"))
        assert c.text == "You have 3 photos with Areeba Khan in them."
        last = query.answer(self.db, query.parse("when was the last photo of Areeba"))
        assert "9 March 2026" in last.text and [n.path for n in last.nodes] == ["/photos/ab.jpg"]

    def test_only_opted_in_folders_count(self):
        self._name()
        paths = {n.path for n in query.answer(self.db, query.parse("photos of Areeba")).nodes}
        assert "/elsewhere/z.jpg" not in paths

    def test_two_people_means_photos_with_both(self):
        self._name(); self._name("Dan", self.gb)
        r = query.answer(self.db, query.parse("photos of Areeba and Dan"))
        assert [n.path for n in r.nodes] == ["/photos/ab.jpg"]

    def test_ambiguous_first_name_asks(self):
        self._name("Dan Smith"); self._name("Dan Lee", self.gb)
        r = query.answer(self.db, query.parse("photos of Dan"))
        assert "Which Dan" in r.text and "Dan Smith" in r.text and "Dan Lee" in r.text and not r.nodes

    def test_no_photos_message_and_hidden_and_switch_off(self):
        self._name("Maya", self.gb)
        store.hide_cluster(self.db, self.gb)
        assert query.answer(self.db, query.parse("photos of Maya")) is None   # hidden ⇒ not a face person
        store.hide_cluster(self.db, self.gb, False)
        store.set_enabled(self.db, False)
        assert query.answer(self.db, query.parse("photos of Maya")) is None   # master switch off
