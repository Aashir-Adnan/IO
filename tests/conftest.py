import os
import threading
from datetime import datetime
from pathlib import Path

import pytest

from io_assistant.models_domain import AnswerShape, ExtractionResult, Intent

from io_assistant.config import (
    Config, BackendConfig, ResolverConfig, ServiceConfig, VoiceConfig, CaptureConfig,
    UiConfig, FilesConfig, CacheConfig,
)
from io_assistant.db.base import make_engine, make_session_factory, Base
from io_assistant.db import models  # noqa: F401 — register mappers
from sqlalchemy import text

from tests._hygiene import (  # noqa: F401 — re-exported for tests
    ContainerGuardError, _guard_command, assert_test_database_url)


@pytest.fixture
def config() -> Config:
    return Config(
        database_url=os.environ.get(
            "IO_TEST_DATABASE_URL", "postgresql+psycopg://io:io@localhost:5432/io_test"),
        embedding_dim=768,
        backend=BackendConfig(
            profile="light",
            ollama_url=os.environ.get("IO_TEST_OLLAMA_URL", "http://localhost:11434"), ollama_keep_alive="30s",
            instruct_model="qwen3:4b-instruct-2507-q4_K_M", embed_model="nomic-embed-text",
            num_thread=0,
        ),
        resolver=ResolverConfig(
            fuzzy_threshold=92, vector_similarity_threshold=0.85,
            confidence_gate_threshold=0.6,
        ),
        service=ServiceConfig(),
        voice=VoiceConfig(),
        capture=CaptureConfig(),
        ui=UiConfig(warmth=False),   # exact-string tests; tests/test_warmth.py turns it on
        files=FilesConfig(),
        cache=CacheConfig(enabled=False),   # FakeBackend tests re-ask with new answers; tests/test_cache*.py turn it on
    )


TEST_DB_URL = os.environ.get("IO_TEST_DATABASE_URL")
requires_db = pytest.mark.skipif(not TEST_DB_URL, reason="IO_TEST_DATABASE_URL not set")


@pytest.fixture(scope="session", autouse=True)
def _no_container_management():
    if os.environ.get("IO_DOCKER_TESTS") == "1":
        yield
        return
    import subprocess

    real_popen, real_system = subprocess.Popen, os.system

    class GuardedPopen(real_popen):
        def __init__(self, args, *a, **k):
            _guard_command(args)
            super().__init__(args, *a, **k)

    def guarded_system(cmd):
        _guard_command(cmd)
        return real_system(cmd)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(subprocess, "Popen", GuardedPopen)
        mp.setattr(os, "system", guarded_system)
        yield


if TEST_DB_URL:
    assert_test_database_url(TEST_DB_URL)


def _alembic_config():
    """Alembic config pointed at the TEST database, with absolute paths so it
    works regardless of the pytest working directory."""
    from alembic.config import Config as AlembicConfig

    root = Path(__file__).resolve().parents[1]
    cfg = AlembicConfig(str(root / "alembic.ini"))
    cfg.set_main_option(
        "script_location", str(root / "io_assistant" / "db" / "migrations")
    )
    # migrations/env.py honours an explicitly-set sqlalchemy.url first.
    cfg.set_main_option("sqlalchemy.url", TEST_DB_URL)
    return cfg


@pytest.fixture(scope="session")
def engine():
    """Test schema is built by the real Alembic migration, not create_all —
    so the migration DDL (indexes, HNSW, NOT NULL defaults) is exercised."""
    if not TEST_DB_URL:
        pytest.skip("IO_TEST_DATABASE_URL not set")
    from alembic import command

    eng = make_engine(TEST_DB_URL)
    with eng.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        # Leftovers from an older create_all-built schema would collide with
        # the migration's CREATE TABLEs; start from a known-empty database.
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
    Base.metadata.drop_all(eng)

    cfg = _alembic_config()
    command.upgrade(cfg, "head")
    yield eng
    command.downgrade(cfg, "base")


@pytest.fixture
def db(engine):
    """Function-scoped session wrapped in a rolled-back transaction."""
    connection = engine.connect()
    trans = connection.begin()
    Session = make_session_factory(connection)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        trans.rollback()
        connection.close()


class FakeBackend:
    def __init__(self):
        self._intent: Intent = "unknown"
        self._extraction = ExtractionResult()
        self._plan: dict = {}
        self._answer = ""
        self._ack = ""
        self._file_summary = {"summary": "", "names": [], "references": []}
        self._file_answer = ""
        self.last_files = None
        self.last_summarize = None
        self.calls: list[str] = []
        self.last_context: str | None = None

    def _ctx(self, c):
        if c:
            self.last_context = c

    def set_intent(self, i: Intent):
        self._intent = i

    def set_extraction(self, r: ExtractionResult):
        self._extraction = r

    def set_answer(self, s: str):
        self._answer = s

    def set_plan(self, d: dict):
        self._plan = d

    def set_agent_turns(self, turns):
        """turns: AgentTurn list returned in order by agent_step."""
        self._agent_turns = list(turns)

    def agent_step(self, messages, tools):
        from io_assistant.agent.types import AgentTurn
        self.calls.append("agent_step")
        self.last_agent_messages = [dict(x) for x in messages]
        self.last_agent_tools = list(tools)
        turns = getattr(self, "_agent_turns", [])
        return turns.pop(0) if turns else AgentTurn(text=self._answer, tool_calls=[])

    def set_decide(self, plan):
        """plan: a models_domain.Plan (enables combined-mode `decide`)."""
        self._decide_plan = plan

    def decide(self, utterance, now, *, context=None, files_enabled=False, web_enabled=False):
        self._ctx(context)
        self.calls.append("decide")
        plan = getattr(self, "_decide_plan", None)
        if plan is None:
            from io_assistant.backend.interface import BackendParseError
            raise BackendParseError("no decide plan set on FakeBackend")
        return plan

    def summarize_chat(self, gist: str, turns: str) -> str:
        """The background gist polish; `set_gist_polish(text, delay=...)`
        scripts it. `delay` makes it slow, polling `_interrupt` like the real
        streaming call does (ModelCallPreempted when a chat turn starts)."""
        import time
        from io_assistant.backend.interface import ModelCallPreempted
        self.calls.append("summarize_chat")
        self.last_gist_input = (gist, turns)
        end = time.monotonic() + getattr(self, "_gist_delay", 0.0)
        while time.monotonic() < end:
            if getattr(self, "_interrupt", None) and self._interrupt():
                self.gist_aborted = True
                raise ModelCallPreempted("a chat turn started")
            time.sleep(0.005)
        return getattr(self, "_gist", "GIST")

    def set_gist_polish(self, text: str, delay: float = 0.0):
        self._gist, self._gist_delay = text, delay

    def set_interrupt(self, fn):
        self._interrupt = fn

    def set_explain(self, s: str):
        self._explain = s

    def explain(self, question: str, *, context: str | None = None) -> str:
        self.calls.append("explain")
        self.last_explain_context = context or ""
        return getattr(self, "_explain", "")

    def set_ack(self, s: str):
        self._ack = s

    def set_split(self, parts):
        """parts: list[str] the split call returns, or an Exception it raises."""
        self._split = parts

    def split_message(self, text: str) -> list[str]:
        self.calls.append("split")
        self.split_inputs = getattr(self, "split_inputs", []) + [text]
        s = getattr(self, "_split", None)
        if isinstance(s, Exception):
            raise s
        return list(s) if s is not None else [text]

    def set_turns(self, mapping):
        """{utterance text: (intent, ExtractionResult)} — per-utterance
        route/extract answers, for multi-part turns."""
        self._by_text = dict(mapping)

    def route(self, utterance: str, *, context: str | None = None) -> Intent:
        self._ctx(context)
        self.calls.append("route")
        by = getattr(self, "_by_text", {})
        if utterance in by:
            return by[utterance][0]
        return self._intent

    def label_names(self, names, text):
        """Labels from the scripted extraction's people/places/items."""
        self.calls.append("label_names")
        kinds = {**{p.name: "person" for p in self._extraction.people},
                 **{p.name: "place" for p in self._extraction.places},
                 **{i.name: "thing" for i in self._extraction.items}}
        return {n: kinds.get(n, "other") for n in names}

    def extract(self, utterance: str, now: datetime, *, context: str | None = None) -> ExtractionResult:
        self._ctx(context)
        self.calls.append("extract")
        by = getattr(self, "_by_text", {})
        if utterance in by:
            return by[utterance][1]
        return self._extraction

    def plan(self, question: str, now: datetime, *, context: str | None = None) -> dict:
        self._ctx(context)
        self.calls.append("plan")
        return self._plan

    def phrase(self, question, rows, shape, *, context: str | None = None) -> str:
        self._ctx(context)
        self.calls.append("phrase")
        self.last_phrase_rows = rows
        return self._answer

    def acknowledge(self, facts: str, *, context: str | None = None) -> str:
        self._ctx(context)
        self.calls.append("acknowledge")
        return self._ack

    def set_file_summary(self, d):
        self._file_summary = d

    def set_file_answer(self, s):
        self._file_answer = s

    def summarize_file(self, title, head_text, *, mime=None):
        self.calls.append("summarize_file")
        self.last_summarize = (title, head_text)
        return self._file_summary

    def answer_from_files(self, question, files, shape, *, context=None):
        self._ctx(context)
        self.calls.append("answer_from_files")
        self.last_files = files
        return self._file_answer

    def set_theme(self, patch):
        """The galaxy-theme proposal: a dict, or an Exception to raise."""
        self._theme = patch

    def propose_theme(self, request, planet, current, presets):
        self.calls.append("propose_theme")
        self.last_theme_args = (request, planet, current, list(presets))
        t = getattr(self, "_theme", {})
        if isinstance(t, Exception):
            raise t
        return t


    def set_composed(self, d):
        self._composed = d

    def set_mail_summary(self, s):
        self._mail_summary = s

    def compose_mail(self, instruction, *, to_name, reply_to):
        self.calls.append("compose_mail")
        self.last_compose = (instruction, to_name, reply_to)
        c = getattr(self, "_composed", None)
        if isinstance(c, Exception):
            raise c
        return c or {"subject": "Hello", "body": instruction}

    def summarize_mail(self, question, messages):
        self.calls.append("summarize_mail")
        self.last_mail = messages
        return getattr(self, "_mail_summary", "summary")


@pytest.fixture
def fake_backend():
    return FakeBackend()


class FakeSpeaker:
    def __init__(self):
        self.said: list[str] = []
        self.synth_calls: list[str] = []

    def say(self, text: str) -> None:
        self.said.append(text)

    def synthesize(self, text: str) -> bytes:
        self.synth_calls.append(text)
        return b"RIFF\x00\x00\x00\x00WAVEfmt "


@pytest.fixture
def fake_speaker():
    return FakeSpeaker()


class FakeTranscriber:
    def __init__(self):
        self._text = ""
        self._conf = None
        self.calls: list[str] = []

    def set_text(self, s):
        self._text = s

    def set_confidence(self, c):
        self._conf = c

    def transcribe(self, wav_path: str):
        from io_assistant.transcribe.interface import Transcript

        self.calls.append(wav_path)
        return Transcript(text=self._text, confidence=self._conf)


@pytest.fixture
def fake_transcriber():
    return FakeTranscriber()


class StubEmbedder:
    """Deterministic embedder for tests — 768-d zeros unless a mapping hit."""

    def __init__(self, mapping: dict | None = None):
        self.mapping = mapping or {}
        self.calls: list[str] = []

    def embed_one(self, t: str) -> list[float]:
        self.calls.append(t)
        return self.mapping.get(t, [0.0] * 768)

    def embed(self, ts: list[str]) -> list[list[float]]:
        return [self.embed_one(t) for t in ts]


@pytest.fixture
def stub_embedder():
    return StubEmbedder()


# --------------------------------------------------------------------------- #
# ui_page — opt-in Playwright DOM smoke (IO_UI_TESTS=1)
# --------------------------------------------------------------------------- #

_UI_ROOT = Path(__file__).resolve().parent.parent / "frontend"
_UI_FIX = Path(__file__).resolve().parent / "fixtures" / "ui"


def _ui_fixture(name: str):
    import json as _json

    return _json.loads((_UI_FIX / name).read_text())


def _make_ui_server():
    import json as _json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    ui_prefs = {"tour_seen": True}   # tests that want the tour set it False

    canned_get = {
        "/ui/prefs": lambda: dict(ui_prefs),
        "/standby": lambda: _ui_fixture("standby.json"),
        "/voice/health": lambda: _ui_fixture("voice_health.json"),
        "/conversations": lambda: _ui_fixture("conversations.json"),
        "/conversation": lambda: _ui_fixture("conversation.json"),
        "/health": lambda: {"ok": True, "database": True, "backend_provider": "fake"},
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # silence
            pass

        def _send_json(self, obj, status=200):
            body = _json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in canned_get:
                return self._send_json(canned_get[path]())
            if path.startswith("/entity/"):
                return self._send_json(
                    {"etype": "person", "id": 1, "name": "Nafay",
                     "subtitle": "FRIEND · 3 NOTES", "confidence": 0.82, "facts": []}
                )
            rel = path.lstrip("/") or "index.html"
            if path in ("/", "/app", "/app/"):
                rel = "index.html"
            fp = (_UI_ROOT / rel).resolve()
            if not str(fp).startswith(str(_UI_ROOT.resolve())) or not fp.is_file():
                self.send_response(404)
                self.end_headers()
                return
            ctype = {
                ".js": "text/javascript", ".css": "text/css",
                ".html": "text/html", ".woff2": "font/woff2",
                ".json": "application/json",
            }.get(fp.suffix, "application/octet-stream")
            data = fp.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_PUT(self):
            path = self.path.split("?", 1)[0]
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if path == "/ui/prefs":
                ui_prefs.update(_json.loads(body or b"{}"))
                return self._send_json(dict(ui_prefs))
            self._send_json({}, status=404)

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            if path == "/conversation":
                return self._send_json({"conversation_id": 99})
            if path == "/utterance":
                return self._send_json(_ui_fixture("turn_answer.json"))
            if path == "/voice":
                out = dict(_ui_fixture("turn_answer.json"))
                out.update(transcript="how long at granjur", transcript_confidence=0.9)
                return self._send_json(out)
            self._send_json({}, status=404)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.ui_prefs = ui_prefs
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


@pytest.fixture
def ui_page():
    if os.environ.get("IO_UI_TESTS") != "1":
        pytest.skip("UI smoke is opt-in: set IO_UI_TESTS=1")
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        pytest.skip("playwright not installed (uv add --group dev playwright)")

    srv, base = _make_ui_server()
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.launch()
    except Exception as e:  # chromium not installed
        pw.stop()
        srv.shutdown()
        pytest.skip(f"chromium unavailable: {e} — run `uv run playwright install chromium`")

    ctx = browser.new_context(permissions=["microphone"])
    page = ctx.new_page()

    class UiPage:
        def __init__(self):
            self.page = page
            self.base = base
            self.prefs = srv.ui_prefs

        def open(self):
            page.goto(f"{base}/app/")
            page.wait_for_function("window.__ctx !== undefined")
            return self

        def goto_view(self, name):
            page.evaluate("v => window.__ctx.store.set({ view: v })", name)
            page.wait_for_timeout(50)

        def send(self, text):
            page.evaluate("t => window.__ctx.store.get()", None)

        def eval(self, js, *arg):
            return page.evaluate(js, *arg) if arg else page.evaluate(js)

        def wait_for(self, selector, **kw):
            page.wait_for_selector(selector, **kw)

    up = UiPage()
    try:
        yield up
    finally:
        ctx.close()
        browser.close()
        pw.stop()
        srv.shutdown()


# --------------------------------------------------------------------------- #
# Multi-device sync: separate real databases, one per "device".
# --------------------------------------------------------------------------- #
_SYNC_DBS = ("io_sync_a", "io_sync_b", "io_sync_c")


@pytest.fixture(scope="session")
def _sync_db_urls():
    """Create (if missing) and migrate one database per simulated device."""
    if not TEST_DB_URL:
        pytest.skip("IO_TEST_DATABASE_URL not set")
    from alembic import command
    from alembic.config import Config as AlembicConfig
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url

    base = make_url(TEST_DB_URL)
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    urls = {}
    with admin.connect() as conn:
        for name in _SYNC_DBS:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}).scalar()
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{name}"'))
            urls[name] = base.set(database=name).render_as_string(hide_password=False)
    admin.dispose()

    root = Path(__file__).resolve().parents[1]
    for url in urls.values():
        eng = make_engine(url)
        with eng.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        eng.dispose()
        cfg = AlembicConfig(str(root / "alembic.ini"))
        cfg.set_main_option("script_location", str(root / "io_assistant" / "db" / "migrations"))
        cfg.set_main_option("sqlalchemy.url", url)
        command.upgrade(cfg, "head")
    return urls


@pytest.fixture
def devices(_sync_db_urls):
    """{"a": sessionmaker, "b": ..., "c": ...} — real committing sessions on
    three empty, fully migrated databases (emptied before each test)."""
    out, engines = {}, []
    for key, name in zip("abc", _SYNC_DBS):
        eng = make_engine(_sync_db_urls[name])
        engines.append(eng)
        with eng.begin() as conn:
            tables = [r[0] for r in conn.execute(text(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                "AND tablename <> 'alembic_version'"))]
            conn.execute(text("TRUNCATE " + ", ".join(f'"{t}"' for t in tables)
                              + " RESTART IDENTITY CASCADE"))
        out[key] = make_session_factory(eng)
    yield out
    for eng in engines:
        eng.dispose()
