"""Whisper biasing prompt, built from the DB."""
import pytest
from sqlalchemy import text

from io_assistant.db import models as m
from io_assistant.resolve import names as nm
from tests.conftest import requires_db


@requires_db
def test_prompt_lists_names_people_first_and_is_capped(db):
    db.add_all([m.Person(canonical_name="Al Ameer", aliases=["a neice"]),
                m.Place(name="Cafe Nero"), m.Item(name="Kindle")])
    db.add_all([m.Person(canonical_name=f"Person Number{i:03d}", aliases=[]) for i in range(80)])
    db.flush()
    p = nm.bias_prompt(db)
    assert p.startswith("Names: ") and len(p) <= nm.BIAS_CHARS + 2
    assert "Al Ameer" in p
    assert "a neice" not in p          # a stored mishearing must not bias toward itself
    assert p.count(",") >= 5


@requires_db
def test_prompt_skips_common_words_and_dedupes(db):
    db.add_all([m.Item(name="milk"), m.Person(canonical_name="Mehnaz"), m.Place(name="mehnaz")])
    db.flush()
    assert nm.bias_prompt(db) == "Names: Mehnaz."


@requires_db
def test_empty_db_gives_empty_prompt(db):
    assert nm.bias_prompt(db) == ""


@requires_db
def test_names_bias_refreshes_when_an_entity_changes(db):
    nb = nm.NamesBias(lambda: db)
    assert nb.prompt() == ""
    db.add(m.Person(canonical_name="Zeynep"))
    db.flush()
    assert nb.prompt() == "Names: Zeynep."
    db.execute(text("UPDATE people SET canonical_name='Zeynep Kaya', updated_at=now()+interval '1 second'"))
    assert nb.prompt() == "Names: Zeynep Kaya."


def test_prompt_failure_never_breaks_transcription():
    def boom():
        raise RuntimeError("db down")
    assert nm.NamesBias(boom).prompt() == ""


def test_whisper_transcriber_passes_the_prompt(config):
    from io_assistant.transcribe.whisper import WhisperTranscriber

    seen = {}

    class Seg:
        text, avg_logprob = " hi", -0.1

    class Model:
        def transcribe(self, path, **kw):
            seen.update(kw)
            return [Seg()], None

    t = WhisperTranscriber(config, bias=lambda: "Names: Al Ameer.")
    t._model = Model()
    assert t.transcribe("x.wav").text == "hi"
    assert seen["initial_prompt"] == "Names: Al Ameer."
    t2 = WhisperTranscriber(config)
    t2._model = Model()
    t2.transcribe("x.wav")
    assert seen["initial_prompt"] is None
