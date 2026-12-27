from __future__ import annotations

import base64
import logging
import os
import secrets
import sys
import threading
import tempfile
from pathlib import Path

import httpx

from fastapi import FastAPI, Form, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from sqlalchemy import func, select, text
from fastapi.staticfiles import StaticFiles

from io_assistant.config import Config
from io_assistant.conversation.manager import ContextManager
from io_assistant.conversation.pending import Candidate, PendingQuestion, match_answer
from io_assistant.conversation.summariser import Summariser
from io_assistant.conversation.store import ConversationStore
from io_assistant.db import models as m
from io_assistant.db.base import make_engine, make_session_factory
from io_assistant.orchestrator import Orchestrator, PendingComplete, PendingStore
from io_assistant.service.schemas import (
    WakeIn,
    PhoneCompleteIn,
    CaptionConfirmIn,
    CaptionIn,
    CaptionOut,
    ConversationOut,
    ConversationSummary,
    FileContentOut,
    FileForgetIn,
    FileForgetOut,
    FileOpenIn,
    MailAttachmentIn,
    FileRegisterIn,
    FileRegisterOut,
    FileReindexIn,
    FileReindexOut,
    FilesListOut,
    HealthOut,
    NewConversationOut,
    RecordEditIn,
    TurnResponse,
    UtteranceIn,
    VoiceHealthOut,
    VoiceOut,
)
from io_assistant.service.panels import (
    entity_panel, record_brief, records_list, standby_panel,
)
from io_assistant.service.voice import VoiceModels, VoiceUnavailable
from io_assistant.service import ui_prefs
from io_assistant.service.ui_prefs import UiPrefs
from io_assistant.widgets.store import WidgetsDoc
from io_assistant.galaxy.themes import Theme, ThemeStore
from io_assistant.resolve.dates import local_now as _local_now

log = logging.getLogger(__name__)

__all__ = ["create_app"]


# One /ws/transcribe session keeps its audio in memory only (never on disk, never
# logged); cap it so a stuck client can't grow it forever. 16 kHz mono PCM16.
MAX_STREAM_SECONDS = 180
MAX_STREAM_BYTES = MAX_STREAM_SECONDS * 16_000 * 2
# Listen-back: the last utterance (raw mic + what Whisper was given) lives in this
# process's memory only, is replaced by the next one and forgotten after this long.
# Never written to disk, logged, synced or sent anywhere.
LAST_AUDIO_TTL_S = 300


def _quiet(fn):
    try:
        fn()
    except Exception:  # noqa: BLE001 — a failed warm-up surfaces on the first real pass
        pass


def _chunk_rms(b: bytes) -> float:
    import numpy as np

    x = np.frombuffer(b[: len(b) // 2 * 2], dtype="<i2").astype("float32") / 32768.0
    return float(np.sqrt((x ** 2).mean())) if x.size else 0.0


def _summary_backend(config, orchestrator):
    """The summariser's own model handle (so its interrupt never touches the
    chat backend's): a second LocalBackend on the SAME model and options —
    Ollama keeps one model loaded and never reloads for it. A test double
    backend (no `set_interrupt`) is used as is. None: polish off."""
    if not config.context.polish:
        return None
    main = getattr(orchestrator, "_backend", None)
    from io_assistant.backend.local import LocalBackend

    if isinstance(main, LocalBackend):
        return LocalBackend(config)
    return main if hasattr(main, "summarize_chat") and hasattr(main, "set_interrupt") else None


def create_app(
    config: Config,
    *,
    orchestrator=None,
    engine=None,
    conversations: ConversationStore | None = None,
    voice=None,
    import_backend=None,
) -> FastAPI:
    app = FastAPI(title="io", version="0.1.0")

    # Background workers register their stop() here; one shutdown hook stops
    # them all at once against a shared deadline (lifecycle.stop_concurrently)
    # instead of each joining its own 2 s timeout in turn.
    stoppers: list = []
    app.state.stoppers = stoppers

    @app.on_event("shutdown")
    def _stop_workers():
        from io_assistant.service.lifecycle import stop_concurrently

        stop_concurrently(stoppers, timeout=2.0)


    # Phone pairing + the remote-token check (http AND websocket routes; the
    # desktop window on loopback is exempt). See service/pairing.py.
    from io_assistant.service import pairing

    app.add_middleware(pairing.RemoteAuth, state=app.state)
    pairing.register(app, config)

    eng = engine if engine is not None else make_engine(config.database_url)
    factory = make_session_factory(eng)
    if orchestrator is None:
        orchestrator = Orchestrator(config, session_factory=factory)
    store = conversations or ConversationStore(factory)

    app.state.config = config
    app.state.engine = eng
    app.state.orchestrator = orchestrator
    app.state.conversations = store
    app.state.voice = voice or VoiceModels(config)
    from io_assistant.resolve.names import NamesBias
    if hasattr(app.state.voice, "names_bias"):       # Whisper hears the user's own names
        app.state.voice.names_bias = NamesBias(factory).prompt
    app.state.pending: dict[str, PendingStore | PendingComplete] = {}
    app.state.recall_ms = 0
    from io_assistant.cancel import TurnRegistry

    app.state.turns = TurnRegistry()
    from io_assistant.importer.worker import TurnGate

    # chat turns in flight; the import worker waits for them (resource budget)
    app.state.turn_gate = TurnGate()

    ctxm = ContextManager(factory, pending_ttl_s=config.context.pending_ttl_s)
    app.state.context = ctxm
    summariser = Summariser(
        ctxm, factory, _summary_backend(config, orchestrator), app.state.turn_gate,
        polish=config.context.polish, every=config.context.polish_every,
        idle_s=config.context.polish_idle_s)
    app.state.summariser = summariser
    if engine is None:                       # production: the worker thread
        summariser.start()
        stoppers.append(summariser.stop)
    app.state.token_for: dict[int, tuple[str, float]] = {}   # chat -> its last gate token

    def _bridge_token(conv_id: int, text: str):
        """A gate (yes/no, pick one) that the UI offers as buttons can also be
        answered by typing. Returns (pending, reply): the live pending the typed
        text answers, or a plain reply when the answer is a refusal that
        needs no model, or (None, None) when the text is a new request."""
        import time as _t

        tok = app.state.token_for.pop(conv_id, None)
        if tok is None or _t.time() - tok[1] > config.context.pending_ttl_s:
            return None, None
        pend = app.state.pending.get(tok[0])
        head = getattr(pend, "head", pend)       # a compound turn's queue: its head
        if head is None:
            return None, None
        from io_assistant.coding.turn import PendingCodingChoice
        n = (len(head.candidate_ids) if isinstance(head, PendingComplete)
             else len(head.candidates) if isinstance(head, PendingCodingChoice) else 0)
        probe = PendingQuestion(handler="", original="", question="",
                                yes_no=not n,
                                candidates=[Candidate(str(i), "") for i in range(n)])
        ans = match_answer(probe, text)
        if ans is None:
            return None, None                     # a new request: the gate is dropped
        app.state.pending.pop(tok[0], None)
        if ans.kind == "no" and isinstance(head, PendingStore):
            return None, "Okay — I won't store that. Say it differently and I'll try again."
        return pend, None

    def _run(body: UtteranceIn, on_progress=None) -> TurnResponse:
        with app.state.turns.turn() as tok:      # Stop cancels this token (POST /stop)
            return _run_turn(body, on_progress, tok)

    def _close_pending(p) -> None:
        """A discarded gate: close the agent session a paused run kept open."""
        for q in (p, getattr(p, "head", None), *getattr(p, "queued", ())):
            sess = getattr(q, "session", None)
            if sess is not None:
                try:
                    sess.rollback()
                finally:
                    sess.close()

    @app.post("/stop")
    def stop():
        """Stop the running turn (model call, tools, file/Drive/mail work) and
        forget any approval it was waiting on. Safe to call twice or after the
        turn finished: then it stops nothing."""
        import logging

        n = app.state.turns.stop()
        gates = list(app.state.pending.values())
        app.state.pending.clear()
        for g in gates:
            _close_pending(g)
        for conv_id in list(app.state.token_for):
            ctxm.set_pending(conv_id, None)
        app.state.token_for.clear()
        logging.getLogger("io.stop").info("stop: %d turn(s) cancelled, %d gate(s) dropped", n, len(gates))
        return {"stopped": n, "gates_dropped": len(gates)}

    def _run_turn(body: UtteranceIn, on_progress, tok) -> TurnResponse:
        import time

        t0 = time.perf_counter()
        # the whole turn counts as "a chat turn in flight" from its first
        # moment: the background summariser yields to it at once
        with app.state.turn_gate.busy():
            pending = None
            if body.confirm_token:
                pending = app.state.pending.pop(body.confirm_token, None)

            # no id: continue only a conversation active in the last 30 min
            conv_id = body.conversation_id or store.ensure_active(idle_min=30)
            # A gated store replays its own text; a gated completion needs the
            # reply the user just typed ("the first one").
            text_arg = body.text or getattr(pending, "text", "")
            text_in = getattr(pending, "text", None) or body.text
            store.append(conv_id, "user", text_in, source=body.source)
            # this chat's own context: running summary + recent turns
            history = ctxm.context(conv_id)

            ask = None
            short = None
            if pending is None and not body.confirm_token:
                pending, short = _bridge_token(conv_id, body.text)
                if pending is None and short is None:
                    ask = ctxm.pending(conv_id)
            else:
                app.state.token_for.pop(conv_id, None)

            if short is not None:
                from io_assistant.orchestrator import HandleResult
                result = HandleResult("store", None, short, intent_kind="ack")
            elif pending is not None:
                result = orchestrator.handle(text_arg or body.text, pending=pending,
                                             history=history, on_progress=on_progress)
            else:
                result = orchestrator.handle(
                    body.text, source=body.source, history=history,
                    on_progress=on_progress, ask=ask,
                )
            if ask is not None or result.ask is not None:
                ctxm.set_pending(conv_id, result.ask)     # None clears
            if result.decision:
                ctxm.note(conv_id, result.decision)
        if result.intent == "query":
            ms = int((time.perf_counter() - t0) * 1000)
            prev = app.state.recall_ms
            app.state.recall_ms = ms if prev == 0 else (prev * 3 + ms) // 4

        if result.pending is not None and tok.is_set():     # stopped as it finished: no gate
            from io_assistant.cancel import stopped_text
            _close_pending(result.pending)
            result.pending, result.message = None, stopped_text(tok.notes)
            result.intent_kind = "answer"
        msg_id = store.append(
            conv_id, "assistant", result.message,
            kind=result.intent_kind, intent=result.intent, source=body.source,
        )
        poke = getattr(getattr(app.state, "sync", None), "poke", None)
        if poke is not None:                      # sync soon after a write
            poke()
        summariser.kick(conv_id)                  # fold + polish, after the reply

        token = None
        if result.pending is not None:
            token = secrets.token_urlsafe(8)
            app.state.pending[token] = result.pending
            app.state.token_for[conv_id] = (token, time.time())

        return TurnResponse(
            kind=result.intent_kind,
            intent=result.intent,
            text=result.message,
            shape=result.shape,
            cards=[c.model_dump(mode="json") for c in result.cards],
            pending_token=token,
            gate_kind=result.gate_kind if token else None,
            ask_open=result.ask is not None and not result.ask.quiet,
            conversation_id=conv_id,
            conversation_title=store.title(conv_id),
            message_id=msg_id,
            cached=result.cached,
        )

    @app.get("/cache")
    def cache_stats():
        """Hit / miss counts of the response caches (diagnostics)."""
        return orchestrator.cache.stats()

    @app.get("/")
    def root():
        return {"service": "io", "status": "ok"}

    @app.get("/health", response_model=HealthOut)
    def health():
        db_ok = True
        try:
            with eng.connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception:
            db_ok = False
        return HealthOut(
            ok=db_ok, database=db_ok, backend_provider="local"
        )

    @app.post("/utterance", response_model=TurnResponse)
    def utterance(body: UtteranceIn):
        return _run(body)

    # ── Voice studio (Settings → Voice) ─────────────────────────────────────
    from io_assistant.service.voice import NEEDS_DOWNLOAD, PreviewGate
    from io_assistant.speak import studio as vstudio

    app.state.preview_gate = PreviewGate()
    # [voice] keys from before Kokoro became the only engine; saving drops them.
    OBSOLETE_VOICE_KEYS = ("engine", "tts_voice", "voices_dir", "piper_bin", "length_scale", "noise_scale",
                           "noise_w_scale", "gap_sentence", "gap_clause", "pitch", "kokoro_voice_b",
                           "kokoro_mix", "kokoro_model")

    def _speech_stream(speaker, text: str, release=None):
        """NDJSON: one {"audio_b64"} line per chunk as it is synthesised (playback
        can start after the first), then {"done": true, ...} — or {"error"} if it
        fails midway. Every sentence of `text` is spoken; nothing is cut."""
        import json as _json
        import time as _time

        from io_assistant.speak import audio as _audio

        def gen():
            t0 = _time.monotonic()
            first, seconds, n = None, 0.0, 0
            try:
                for wav in speaker.stream(text):
                    if first is None:
                        first = _time.monotonic() - t0
                    x, rate = _audio.from_wav(wav)
                    seconds += len(x) / rate
                    n += 1
                    yield _json.dumps({"audio_b64": base64.b64encode(wav).decode("ascii")}) + "\n"
                yield _json.dumps({"done": True, "chunks": n, "seconds": round(seconds, 2),
                                   "synth_seconds": round(_time.monotonic() - t0, 2),
                                   "first_audio_seconds": round(first or 0.0, 2)}) + "\n"
            except Exception as e:  # noqa: BLE001
                yield _json.dumps({"error": str(e)}) + "\n"
            finally:
                if release:
                    release()

        return StreamingResponse(gen(), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-store"})

    def _speaker_or_http(make):
        try:
            return make()
        except VoiceUnavailable as e:
            raise HTTPException(status_code=409 if e.reason == NEEDS_DOWNLOAD else 503,
                                detail=e.reason) from e

    @app.get("/voice/studio")
    def studio_state():
        return app.state.voice.studio_state()

    @app.post("/voice/studio/preview")
    def studio_preview(body: dict):
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(status_code=400, detail="Type a line to hear first.")
        if len(text) > vstudio.PREVIEW_MAX_CHARS:
            raise HTTPException(status_code=400, detail=(
                f"That is {len(text)} characters; the test box takes up to {vstudio.PREVIEW_MAX_CHARS}. "
                "Shorten it, because IO never cuts text off silently."))
        try:
            overrides = vstudio.validate(body.get("settings") or {})
        except vstudio.VoiceSettingsError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        speaker = _speaker_or_http(lambda: app.state.voice.preview_speaker(overrides))
        try:
            release = app.state.preview_gate.acquire()
        except PreviewGate.Busy as e:
            raise HTTPException(status_code=429, detail=str(e)) from e
        return _speech_stream(speaker, text, release)

    @app.post("/voice/speak")
    def voice_speak(body: dict):
        """Speak `text` (a reply) with the saved voice, streamed sentence by sentence."""
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(status_code=400, detail="Nothing to say.")
        if len(text) > vstudio.REPLY_MAX_CHARS:
            raise HTTPException(status_code=413, detail=(
                f"That is {len(text)} characters, more than IO will read aloud in one go "
                f"({vstudio.REPLY_MAX_CHARS})."))
        return _speech_stream(_speaker_or_http(app.state.voice.speaker), text)

    @app.put("/voice/studio")
    def studio_save(body: dict):
        from io_assistant.service import settings_edit as _se

        try:
            values = vstudio.validate(body.get("settings") or {})
        except vstudio.VoiceSettingsError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        _se.write_values(app.state.settings_path, {("voice", k): v for k, v in values.items()},
                         drop=[("voice", k) for k in OBSOLETE_VOICE_KEYS])
        for k, v in values.items():
            setattr(config.voice, k, v)          # replies use it from now on
        app.state.voice.reset_speaker()
        return app.state.voice.studio_state()

    @app.post("/voice/studio/kokoro/download")
    def studio_kokoro_download():
        return app.state.voice.start_kokoro_download()

    @app.get("/voice/health", response_model=VoiceHealthOut)
    def voice_health():
        return app.state.voice.health()

    def _transcribe(transcriber, audio: UploadFile):
        """Speech-to-text of an upload. Stop (POST /stop) ends it between
        segments: 409 "stopped", and the temp file is always removed."""
        from io_assistant import cancel

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp.write(audio.file.read())
            path = tmp.name
        try:
            with app.state.turns.turn():
                return transcriber.transcribe(path)
        except cancel.TurnCancelled:
            raise HTTPException(status_code=409, detail="stopped")
        finally:
            os.unlink(path)

    @app.post("/voice", response_model=VoiceOut)
    def voice_turn(
        audio: UploadFile,
        conversation_id: int | None = Form(None),
        speak: str = Form("1"),
    ):
        try:
            transcriber = app.state.voice.transcriber()
        except VoiceUnavailable as e:
            raise HTTPException(status_code=503, detail=e.reason)

        tr = _transcribe(transcriber, audio)
        if not tr.text.strip():
            raise HTTPException(status_code=422, detail="no speech")

        turn = _run(UtteranceIn(
            text=tr.text, source="voice", conversation_id=conversation_id
        ))

        audio_b64 = None
        if speak == "1" and turn.kind not in ("error",):
            try:
                data = app.state.voice.speaker().synthesize(turn.text)
                audio_b64 = base64.b64encode(data).decode("ascii")
            except VoiceUnavailable:
                audio_b64 = None

        data = turn.model_dump()
        data["audio_b64"] = audio_b64
        # speak="stream": the client fetches the speech from /voice/speak so playback
        # starts after the first sentence; no audio is built here.
        data["stream_audio"] = (speak == "stream" and turn.kind not in ("error",)
                                and app.state.voice.tts_ready())
        return VoiceOut(
            **data,
            transcript=tr.text,
            transcript_confidence=tr.confidence,
        )

    @app.post("/voice/transcribe")
    def voice_transcribe(audio: UploadFile):
        """Speech-to-text only — no turn. Used by the ask bar mic and the
        media caption box. Always available when Whisper is (independent of
        the files feature)."""
        try:
            transcriber = app.state.voice.transcriber()
        except VoiceUnavailable as e:
            raise HTTPException(status_code=503, detail=e.reason)
        tr = _transcribe(transcriber, audio)
        if not tr.text.strip():
            raise HTTPException(status_code=422, detail="no speech")
        return {"transcript": tr.text, "confidence": tr.confidence}

    def _wav16(x) -> bytes:
        import io as _io
        import wave as _wave

        import numpy as _np

        b = _io.BytesIO()
        w = _wave.open(b, "wb")
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes((_np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
        w.close()
        return b.getvalue()

    app.state.last_audio = None            # (monotonic time, raw float32, heard float32)

    def _remember(raw, heard):
        import time as _time

        app.state.last_audio = (_time.monotonic(), raw, heard)

    @app.get("/voice/last/{which}")
    def voice_last(which: str):
        import time as _time

        from fastapi.responses import Response

        got = app.state.last_audio
        if which not in ("raw", "heard") or got is None or _time.monotonic() - got[0] > LAST_AUDIO_TTL_S:
            app.state.last_audio = None if got and which in ("raw", "heard") else app.state.last_audio
            raise HTTPException(status_code=404, detail="Nothing recorded to play back.")
        return Response(_wav16(got[1] if which == "raw" else got[2]), media_type="audio/wav",
                        headers={"cache-control": "no-store"})

    @app.post("/voice/mictest")
    async def voice_mictest(request: Request):
        """Settings → Voice → Test my mic: a short WAV from the page goes through the
        same checks and suppression as a live utterance, and is kept for playback."""
        import io as _io
        import wave as _wave

        import numpy as _np

        from io_assistant.transcribe.denoise import denoise as _denoise
        from io_assistant.transcribe.diagnose import analyze as _analyze

        body = await request.body()
        try:
            w = _wave.open(_io.BytesIO(body))
            if w.getsampwidth() != 2 or w.getnchannels() != 1 or w.getframerate() != 16000 or w.getnframes() > 16000 * 30:
                raise ValueError("expected 16 kHz mono 16-bit audio, up to 30 s")
            raw = _np.frombuffer(w.readframes(w.getnframes()), "<i2").astype("float32") / 32768.0
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"Not a usable recording: {e}") from e
        heard = _denoise(raw) if config.voice.denoise else raw
        _remember(raw, heard)
        return {"raw": _analyze(raw), "heard": _analyze(heard), "denoise": config.voice.denoise}

    @app.post("/voice/warm")
    async def voice_warm():
        """The page is about to record (a wake word fired): load the speech model now."""
        import asyncio as _asyncio

        try:
            warm = getattr(app.state.voice.streamer(), "warm", None)
        except VoiceUnavailable:
            return {"warming": False}
        if warm:
            _asyncio.create_task(_asyncio.to_thread(_quiet, warm))
        return {"warming": bool(warm)}

    @app.get("/voice/input")
    def voice_input_get():
        return {"denoise": config.voice.denoise}

    @app.put("/voice/input")
    def voice_input_put(body: dict):
        from io_assistant.service import settings_edit as _se

        v = body.get("denoise")
        if not isinstance(v, bool):
            raise HTTPException(status_code=400, detail="denoise must be true or false")
        _se.write_values(app.state.settings_path, {("voice", "denoise"): v})
        config.voice.denoise = v
        return {"denoise": v}

    @app.get("/voice/stt")
    def voice_stt_mode():
        """Which STT the client should use: 'whisper-stream' (local real-time),
        'soniox' (cloud real-time), or 'whisper' (local batch)."""
        streaming = config.voice.stt_streaming
        if config.voice.stt_provider == "whisper-stream":
            provider = "whisper-stream"
        elif streaming:
            provider = "soniox"
        else:
            provider = "whisper"
        return {"provider": provider, "streaming": streaming,
                "silence_stop_s": config.voice.silence_stop_s,
                "auto_send": config.voice.auto_send, "denoise": config.voice.denoise,
                "auto_speak": config.ui.auto_speak}

    @app.post("/voice/stream-token")
    def voice_stream_token():
        """Mint a short-lived Soniox token so the browser can stream mic audio
        to Soniox directly — the real SONIOX_API_KEY never leaves the server."""
        from io_assistant.transcribe.soniox import SonioxUnavailable, mint_temp_key
        try:
            return mint_temp_key(config)
        except SonioxUnavailable as e:
            raise HTTPException(status_code=503, detail=e.reason)
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"Soniox token request failed: {e}")

    @app.get("/conversations", response_model=list[ConversationSummary])
    def conversations_list():
        return store.list_conversations()

    @app.get("/conversation/context")
    def conversation_context(id: int):
        """What IO remembers about one chat: its running summary, the optional
        model gist and the question it is waiting on (also for debugging)."""
        from io_assistant.conversation.summary import summary_text

        summ, gist, covered, gist_through = ctxm.state(id)
        pq = ctxm.pending(id)
        return {"summary": summary_text(summ), "gist": gist,
                "folded_through": covered, "gist_through": gist_through,
                "pending": pq.to_json() if pq else None,
                "polished": summariser.polished, "preempted": summariser.preempted,
                "polishing": summariser.polishing}

    @app.post("/conversation", response_model=NewConversationOut)
    def conversation_new():
        return NewConversationOut(conversation_id=store.fresh())

    @app.get("/conversation/active")
    def conversation_active():
        # what a (re)started app resumes: same 30-min rule as a send with no id,
        # and it counts an empty "New chat" that /conversations hides
        cid = store.resumable(idle_min=30)
        return {"conversation_id": cid, "title": store.title(cid) if cid else None}

    @app.get("/conversation", response_model=ConversationOut)
    def conversation_get(id: int | None = None, before: int | None = None):
        cid = id or store.active_id()
        if cid is None:
            cid = store.create()
        return ConversationOut(
            conversation_id=cid,
            messages=store.history(cid, before_id=before),
        )

    @app.get("/entity/{etype}/{entity_id}")
    def entity(etype: str, entity_id: int):
        with factory() as s:
            panel = entity_panel(s, etype, entity_id)
        if panel is None:
            raise HTTPException(status_code=404, detail="entity not found")
        return panel

    @app.delete("/entity/{etype}/{entity_id}")
    def entity_delete(etype: str, entity_id: int):
        model = {"person": m.Person, "place": m.Place,
                 "item": m.Item, "occasion": m.Occasion}.get(etype)
        if model is None:
            raise HTTPException(status_code=400, detail="unknown entity type")
        with factory() as s:
            row = s.get(model, entity_id)
            if row is None:
                raise HTTPException(status_code=404, detail="entity not found")
            s.delete(row)      # link tables cascade
            s.commit()
        return {"deleted": {"etype": etype, "id": entity_id}}

    # --- records: browse / edit / delete (the user cleaning up bad data) ---
    @app.get("/records")
    def records_get(limit: int = 200, kind: str | None = None, domain: str | None = None):
        with factory() as s:
            return records_list(s, limit=limit, kind=kind, domain=domain)

    @app.get("/collections")
    def collections_list():
        with factory() as s:
            out = []
            for c in s.execute(select(m.Collection).order_by(m.Collection.created_at)).scalars():
                base = select(func.count()).select_from(m.Record).where(m.Record.kind == c.kind_slug)
                out.append({
                    "kind_slug": c.kind_slug, "name": c.name, "item_noun": c.item_noun,
                    "open_count": s.execute(base.where(m.Record.status == "open")).scalar_one(),
                    "done_count": s.execute(base.where(m.Record.status == "done")).scalar_one(),
                })
            return out

    @app.patch("/record/{record_id}")
    def record_edit(record_id: int, body: RecordEditIn):
        with factory() as s:
            row = s.get(m.Record, record_id)
            if row is None:
                raise HTTPException(status_code=404, detail="record not found")
            if body.title is not None and body.title.strip():
                if body.title.strip() != row.title:
                    row.title = body.title.strip()
                    try:
                        row.embedding = orchestrator._embedder.embed_one(row.title)
                    except Exception:  # noqa: BLE001
                        pass
            if body.kind is not None:
                row.kind = body.kind.strip() or row.kind
            if body.domain is not None:
                row.domain = body.domain.strip() or None
            if body.status is not None:
                # A cleared status ("") means "open" for task-kinds; `set_record_status`
                # is the one place completed_at is maintained (see tasks/complete.py).
                import datetime as _dt

                from io_assistant.tasks.complete import set_record_status
                set_record_status(s, row, body.status or "open",
                                  _local_now())
            if body.when_phrase is not None:
                import datetime as _dt
                from io_assistant.resolve.dates import ground
                res = ground(body.when_phrase or None, _local_now())
                if body.when_phrase.strip() == "":
                    row.occurred_at = row.due_at = row.ends_at = None
                elif res.ok and res.value is not None:
                    if row.due_at and not row.occurred_at:
                        row.due_at = res.value
                    else:
                        row.occurred_at = res.value
                    row.ends_at = res.end
                else:
                    raise HTTPException(status_code=422, detail=f"couldn't read the date '{body.when_phrase}'")
            s.flush()
            s.commit()
            return record_brief(s, s.get(m.Record, record_id))

    @app.delete("/record/{record_id}")
    def record_delete(record_id: int):
        with factory() as s:
            row = s.get(m.Record, record_id)
            if row is None:
                raise HTTPException(status_code=404, detail="record not found")
            s.delete(row)     # record_* link tables cascade
            s.commit()
        return {"deleted": record_id}

    @app.get("/standby")
    def standby():
        with factory() as s:
            return standby_panel(s, config, app.state.recall_ms)

    @app.post("/window/raise")
    def window_raise():
        """A second app launch calls this so the running instance surfaces its
        window (IO is desktop-only — no browser fallback). 404 when this
        process has no window (headless `io serve`)."""
        from io_assistant.service import runner

        if runner.raise_window():
            return {"raised": True}
        raise HTTPException(status_code=404, detail="no desktop window in this process")

    @app.post("/phone/complete")
    def phone_complete(body: PhoneCompleteIn):
        """The paired phone's model calls (decide / plan / phrase /
        acknowledge, rendered on the phone from the desktop's own prompt
        files) run on this machine's local model. The phone has no model of
        its own and IO never calls a cloud AI; reaching this from the phone
        needs the remote_token (rules/local-first.md case 11)."""
        from io_assistant import cancel
        from io_assistant.backend.local import LocalBackendError

        try:
            with app.state.turns.turn():         # so POST /stop reaches a phone turn
                text = orchestrator._backend.complete(body.system, body.user,
                                                      json_mode=body.json_)
        except cancel.TurnCancelled:
            raise HTTPException(status_code=409, detail="stopped") from None
        except LocalBackendError:
            raise HTTPException(status_code=503,
                                detail="the local model isn't available") from None
        return {"text": text}

    @app.get("/web")
    def web_smoke(q: str, kind: str = "fact"):
        """Smoke/debug endpoint for the web-answers path. 404 when [web] is off."""
        if not config.web.enabled:
            raise HTTPException(status_code=404, detail="web answers are disabled")
        if kind not in ("news", "fact"):
            raise HTTPException(status_code=400, detail="kind must be 'news' or 'fact'")
        import datetime as _dt

        from io_assistant.web.answer import WEB_DOWN, WebAnswerer, WebUnavailable

        answerer = getattr(app.state, "web_answerer", None)
        if answerer is None:
            answerer = WebAnswerer(config, orchestrator._backend)
            app.state.web_answerer = answerer
        with factory() as s:
            try:
                ans = answerer.answer(s, q, kind=kind, now=_local_now())
            except WebUnavailable:
                raise HTTPException(status_code=503, detail=WEB_DOWN) from None
            s.commit()
        if ans is None:
            raise HTTPException(status_code=502, detail="no web answer available")
        return {"text": ans.text, "kind": ans.kind, "tier": ans.tier,
                "sources": ans.sources, "cached": ans.cached}

    app.state.tracker_poller = None
    if config.web.enabled:
        from io_assistant.web.poller import TrackerPoller

        tp = TrackerPoller(factory, config)
        tp.start()
        app.state.tracker_poller = tp

        stoppers.append(tp.stop)   # stopped together at shutdown

    from io_assistant.backend.backfill import EmbeddingBackfiller

    app.state.backfiller = None
    embedder = getattr(orchestrator, "_embedder", None)
    # only when create_app owns its engine (production); tests inject theirs and
    # share one connection, which a background thread must not touch
    if engine is None and embedder is not None:
        backfiller = EmbeddingBackfiller(factory, embedder)
        backfiller.start()
        app.state.backfiller = backfiller

        stoppers.append(backfiller.stop)   # stopped together at shutdown

    from io_assistant.updates.apply import spawn_update
    from io_assistant.updates.release import ReleaseError, apply_release, make_updater

    # an installed build (install.json) updates from Releases, a checkout from git
    updater = make_updater(config)
    app.state.updater = updater
    app.state.spawn_update = spawn_update
    app.state.apply_release = apply_release
    app.state.exit_fn = lambda: threading.Timer(1.0, os._exit, [0]).start()
    # background git fetch only in production (create_app owns its engine)
    if engine is None and config.updates.enabled:
        updater.start()

        stoppers.append(updater.stop)   # stopped together at shutdown

    from io_assistant.widgets import store as widget_store

    app.state.widgets_path = widget_store.default_path()

    @app.get("/widgets")
    def widgets_get():
        return widget_store.load(app.state.widgets_path) or {"layout": None, "settings": {}}

    @app.put("/widgets")
    def widgets_put(doc: WidgetsDoc):
        widget_store.save(app.state.widgets_path, doc)
        return {"ok": True}

    # --- small per-device UI flags (first-run tour) ---
    app.state.ui_prefs_path = ui_prefs.default_path(config.ui.prefs_path)

    @app.get("/ui/prefs")
    def ui_prefs_get():
        return ui_prefs.load(app.state.ui_prefs_path)

    @app.put("/ui/prefs")
    def ui_prefs_put(prefs: UiPrefs):
        # merge: a PUT of {tour_seen: true} must not reset the wake-word switch
        cur = ui_prefs.load(app.state.ui_prefs_path)
        cur.update(prefs.model_dump(exclude_unset=True))
        return ui_prefs.save(app.state.ui_prefs_path, cur)

    # --- "Hey IO" wake word: local detector, only while IO runs (wake/service.py).
    # Built here, started only in production (create_app owns its engine), so a
    # test app never opens a microphone.
    from io_assistant.wake.service import WakeService

    wake = WakeService(config, prefs_path=app.state.ui_prefs_path)
    app.state.wake = wake
    if engine is None and config.wake.enabled:
        wake.start()
    stoppers.append(wake.stop)

    @app.get("/wake")
    def wake_state():
        return app.state.wake.state()

    @app.put("/wake")
    def wake_set(body: WakeIn):
        return app.state.wake.set_enabled(body.enabled)

    @app.post("/wake/download")
    def wake_download():
        return app.state.wake.download()

    @app.post("/wake/takeover")
    def wake_takeover():
        """The page is starting its own microphone for the spoken command:
        returns the audio since the wake phrase (raw int16, 16 kHz; may be
        empty) and releases the detector's microphone."""
        from fastapi import Response

        pre = app.state.wake.takeover()
        return Response(content=pre, media_type="application/octet-stream",
                        headers={"x-sample-rate": "16000"})

    @app.post("/wake/intro-seen")
    def wake_intro_seen():
        return app.state.wake.mark_intro_seen()

    # --- galaxy map: everything IO knows, as planets (read-only) + themes ---
    from io_assistant.galaxy.build import build_galaxy

    app.state.galaxy_themes = ThemeStore(config.ui.galaxy_themes)

    @app.get("/galaxy")
    def galaxy_get():
        with factory() as s:
            return build_galaxy(s, themes=app.state.galaxy_themes)

    @app.put("/galaxy/theme/{planet_id:path}")
    def galaxy_theme_put(planet_id: str, theme: Theme):
        try:
            saved = app.state.galaxy_themes.put(planet_id, theme.model_dump())
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return {"planet": planet_id, "theme": saved}

    @app.delete("/galaxy/theme/{planet_id:path}")
    def galaxy_theme_delete(planet_id: str):
        app.state.galaxy_themes.reset(planet_id)
        return {"planet": planet_id, "reset": True}

    from io_assistant.widgets.weather import WeatherClient

    app.state.weather = WeatherClient()

    def _weather_call(fn, *args):
        try:
            return fn(*args)
        except Exception as e:  # noqa: BLE001 — network, bad payload
            raise HTTPException(status_code=502,
                                detail=f"Couldn't reach the weather service ({type(e).__name__}).")

    @app.get("/weather/search")
    def weather_search(q: str = ""):
        return _weather_call(app.state.weather.search, q)

    @app.get("/weather")
    def weather_forecast(lat: float = Query(ge=-90, le=90), lon: float = Query(ge=-180, le=180)):
        return _weather_call(app.state.weather.forecast, lat, lon)

    from io_assistant.widgets.gmail import GmailConnector

    app.state.gmail = GmailConnector(config)
    try:
        orchestrator.mail = app.state.gmail      # chat mail (mail/turn.py)
    except AttributeError:
        pass                                     # a test stand-in orchestrator

    @app.get("/gmail")
    def gmail_status():
        return app.state.gmail.status()

    @app.post("/gmail/connect")
    def gmail_connect():
        return app.state.gmail.connect()

    @app.post("/gmail/disconnect")
    def gmail_disconnect():
        app.state.gmail.disconnect()
        return {"ok": True}

    @app.get("/gmail/important")
    def gmail_important():
        return app.state.gmail.important()

    from io_assistant.drive.connector import DriveConnector

    app.state.drive = DriveConnector(config)
    try:
        orchestrator.drive = app.state.drive     # chat + agent Drive files (drive/turn.py)
    except AttributeError:
        pass                                     # a test stand-in orchestrator

    @app.get("/drive")
    def drive_status():
        return app.state.drive.status()

    @app.post("/drive/connect")
    def drive_connect():
        return app.state.drive.connect()

    @app.post("/drive/disconnect")
    def drive_disconnect():
        app.state.drive.disconnect()
        return {"ok": True}

    @app.post("/mail/attachment/download")
    def mail_attachment_download(body: MailAttachmentIn):
        """The attachment chip's button: one attachment into IO's own mail
        download folder (the chat command can name another folder). Saves only;
        nothing is opened. Same Gmail client + token as chat mail."""
        from io_assistant.mail import attachments as att
        from io_assistant.mail.turn import UNAVAILABLE
        from io_assistant.widgets.gmail import MailUnavailable

        try:
            client = app.state.gmail.client()
        except MailUnavailable as e:
            raise HTTPException(status_code=409, detail=UNAVAILABLE.get(e.reason, UNAVAILABLE["not_connected"]))
        dest = os.path.expanduser(att.DEFAULT_DIR)
        try:
            saved = att.fetch_attachment(client, body.message_id, body.attachment_id, dest,
                                         filename=body.name or None)
        except att.TooLarge as e:
            raise HTTPException(status_code=413, detail=str(e))
        except att.AttachmentError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except Exception as e:  # noqa: BLE001 — quota, revoked token, network
            raise HTTPException(status_code=502, detail=f"Gmail error: {e}")
        return {"path": str(saved.path), "size": saved.size, "renamed": saved.renamed,
                "name": saved.path.name, "risky": saved.risky}

    from io_assistant.widgets.tasks import alerts as widget_alerts, pending_tasks

    @app.get("/tasks")
    def tasks_pending(limit: int = 50):
        import datetime as _dt

        with factory() as s:
            return pending_tasks(s, _local_now(), limit=max(1, min(limit, 200)))

    @app.get("/alerts")
    def alerts_list():
        import datetime as _dt

        with factory() as s:
            return widget_alerts(s, _local_now())

    from io_assistant.sync.manager import SyncManager

    sync = SyncManager(config, factory)
    app.state.sync = sync
    # background sync only in production (create_app owns its engine)
    if engine is None and config.sync.enabled:
        sync.start()

        stoppers.append(sync.stop)   # stopped together at shutdown

    # ── Claude Code handoff (off unless [coding].enabled): job state for the
    # chat card. Starting / merging happens in chat (coding/turn.py).
    @app.get("/coding/jobs")
    def coding_jobs():
        mgr = getattr(orchestrator, "coding", None)
        return [j.snapshot() for j in mgr.jobs()] if mgr is not None else []

    @app.get("/coding/jobs/{job_id}")
    def coding_job(job_id: str):
        mgr = getattr(orchestrator, "coding", None)
        job = mgr.get(job_id) if mgr is not None else None
        if job is None:
            raise HTTPException(status_code=404, detail="no such handoff")
        return job.snapshot()

    @app.post("/coding/jobs/{job_id}/cancel")
    def coding_cancel(job_id: str):
        mgr = getattr(orchestrator, "coding", None)
        if mgr is None or mgr.get(job_id) is None:
            raise HTTPException(status_code=404, detail="no such handoff")
        return {"cancelled": mgr.cancel(job_id)}

    # ── Import: ChatGPT / Claude / Gemini exports (Account → Import)
    from io_assistant.service import imports as _imports

    # the worker thread only in production (create_app owns its engine)
    _imports.register(app, factory, orchestrator, config,
                      gate=app.state.turn_gate, start=engine is None,
                      backend=import_backend)

    @app.get("/sync")
    def sync_status():
        return app.state.sync.status()

    @app.post("/sync/now")
    def sync_now():
        return app.state.sync.sync_now()

    @app.post("/sync/signin")
    def sync_signin():
        return app.state.sync.sign_in()

    @app.post("/sync/signout")
    def sync_signout():
        app.state.sync.sign_out()
        return {"ok": True}

    # ── IO configuration (Account panel): whitelisted keys → config.local.toml
    from io_assistant.config import config_source
    from io_assistant.service import settings_edit as se

    app.state.settings_path = config_source().with_name("config.local.toml")

    def _settings_body():
        pending = se.pending_values(app.state.settings_path)
        live = se.current_values(config)
        vals = se.current_values(config, pending)
        return {
            "fields": [{"key": f.key, "label": f.label, "kind": f.kind, "group": f.group,
                        "help": f.help, "choices": list(f.choices), "value": vals[f.key]}
                       for f in se.EDITABLE],
            "restart_needed": any(live[k] != v for k, v in pending.items()),
        }

    @app.get("/settings/config")
    def settings_get():
        return _settings_body()

    @app.put("/settings/config")
    def settings_put(changes: dict):
        try:
            se.apply_changes(app.state.settings_path, changes)
        except se.SettingsError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return _settings_body()

    @app.get("/update")
    def update_status(refresh: bool = False):
        if not config.updates.enabled:
            return {"enabled": False, "available": False}
        u = app.state.updater
        st = u.check_now() if refresh else u.status
        return {"enabled": True, "repo": u.repo is not None, **st.as_dict()}

    @app.get("/update/notice")
    def update_notice():
        """What launch-time auto-update did ('Updated to …'); handed out once."""
        from io_assistant.updates.auto import read_notice
        u = app.state.updater
        return (read_notice(u.repo) if u.repo is not None else None) or {}

    @app.post("/update/apply")
    def update_apply():
        u = app.state.updater
        st = u.status
        if not config.updates.enabled or u.repo is None:
            raise HTTPException(status_code=409, detail="Updates aren't available: no git checkout found.")
        if not st.available:
            raise HTTPException(status_code=409, detail="IO is already up to date.")
        if st.kind == "release":
            try:
                app.state.apply_release(u)
            except (ReleaseError, OSError) as e:
                raise HTTPException(status_code=502, detail=f"Update failed: {e}") from e
            app.state.exit_fn()
            return {"ok": True}
        if st.dirty:
            raise HTTPException(
                status_code=409,
                detail="You have local changes to tracked files. Commit or discard them, then try again.")
        app.state.spawn_update(u.repo, "exe" if getattr(sys, "frozen", False) else "dev")
        app.state.exit_fn()
        return {"ok": True}

    app.state.index_queue = None
    if config.files.enabled:
        from io_assistant.files.paths import AccessDenied, AccessGate
        from io_assistant.files.store import FileIndex
        from io_assistant.files.index import FileIndexer
        from io_assistant.files.queue import IndexQueue
        from io_assistant.files.extract import read_document

        gate = AccessGate(config.files)
        file_index = FileIndex(factory)
        indexer = FileIndexer(
            orchestrator._embedder, orchestrator._backend,
            config.files, config.resolver,
        )
        iq = IndexQueue(factory, indexer, gate)
        iq.start()
        app.state.index_queue = iq
        orchestrator._index_queue = iq   # so _file_open defers indexing too

        stoppers.append(iq.stop)   # stopped together at shutdown

        @app.post("/files", response_model=FileRegisterOut)
        def files_register(body: FileRegisterIn):
            with factory() as s:
                try:
                    target = gate.resolve(body.path)
                    res = file_index.register(s, target, gate, config.files)
                    s.commit()
                except AccessDenied as e:
                    raise HTTPException(status_code=400, detail=e.reason)
                iq.enqueue_many(n.path for n in file_index.stale(s))
            return FileRegisterOut(root=str(target), discovered=res.discovered,
                                   skipped=res.skipped)

        @app.get("/files", response_model=FilesListOut)
        def files_list():
            with factory() as s:
                return FilesListOut(
                    enabled=True, roots=file_index.status_summary(s)["roots"])

        @app.delete("/files", response_model=FileForgetOut)
        def files_forget(body: FileForgetIn):
            root = gate.key(gate.resolve(body.path))
            with iq.exclusive():
                iq.discard_under(root, key=lambda p: gate.key(Path(p)))
                with factory() as s:
                    n = file_index.forget(s, root)
                    s.commit()
            fs = getattr(app.state, "faces", None)
            if fs is not None:
                fs.reconcile()        # the photos' faces went with them; drop their crops
            return FileForgetOut(forgotten=n)

        # Offline face library (People view); routes live beside the file ones
        from io_assistant.service import faces as _faces
        _faces.register(app, factory, config, gate=app.state.turn_gate, file_gate=gate,
                        start=engine is None)

        @app.post("/files/reindex", response_model=FileReindexOut)
        def files_reindex(body: FileReindexIn):
            with factory() as s:
                paths = [n.path for n in file_index.stale(s)]
            iq.enqueue_many(paths)
            return FileReindexOut(queued=len(paths))

        @app.get("/files/status")
        def files_status():
            with factory() as s:
                d = file_index.status_summary(s)
            d["queue_depth"] = iq.depth()
            return d

        @app.get("/files/content", response_model=FileContentOut)
        def files_content(path: str):
            p = gate.resolve(path)
            with factory() as s:
                try:
                    gate.assert_allowed(
                        p, registered_keys=file_index.authorized_keys(s))
                except AccessDenied as e:
                    raise HTTPException(status_code=400, detail=e.reason)
            doc = read_document(p, config.files)
            if doc.status != "ok":
                raise HTTPException(status_code=404, detail=doc.status)
            return FileContentOut(path=str(p), title=doc.title, text=doc.text[:20000])

        @app.get("/files/text")
        def files_text(path: str, max_bytes: int = 400_000):
            """Any text-like file, decided by its content (not its extension),
            shown read-only in the viewer. Binary -> 415; long -> truncated."""
            from io_assistant.files.textio import decode_text, detect

            p = gate.resolve(path)
            with factory() as s:
                try:
                    gate.assert_allowed(p, registered_keys=file_index.authorized_keys(s))
                except AccessDenied as e:
                    raise HTTPException(status_code=400, detail=e.reason)
            if not p.is_file():
                raise HTTPException(status_code=404, detail="not a file")
            max_bytes = max(1000, min(max_bytes, 2_000_000))
            with open(p, "rb") as f:
                raw = f.read(max_bytes + 1)
            info = detect(raw[:max_bytes])
            if not info.is_text:
                raise HTTPException(status_code=415, detail="binary")
            cut = len(raw) > max_bytes
            text = decode_text(raw[:max_bytes], info)
            if cut:
                text += "\n…[the file continues; IO can read the rest]"
            return {"path": str(p), "title": p.name, "text": text, "truncated": cut}

        # --- media (Phase 2C) ------------------------------------------
        import datetime as _dt

        from io_assistant.files.caption import PendingCaption, apply_caption
        from io_assistant.files.command import resolve_folder
        from io_assistant.files.gallery import open_folder as _open_folder
        from io_assistant.files.thumbs import make_thumb

        app.state.caption_pending: dict[str, PendingCaption] = {}

        def _assert_allowed(p):
            with factory() as s:
                gate.assert_allowed(
                    p, registered_keys=file_index.authorized_keys(s))

        @app.get("/files/raw")
        def files_raw(path: str):
            p = gate.resolve(path)
            try:
                _assert_allowed(p)
            except AccessDenied as e:
                raise HTTPException(status_code=400, detail=e.reason)
            if not p.is_file():
                raise HTTPException(status_code=404, detail="not found")
            return FileResponse(str(p))

        @app.get("/files/thumb")
        def files_thumb(path: str):
            p = gate.resolve(path)
            try:
                _assert_allowed(p)
            except AccessDenied as e:
                raise HTTPException(status_code=400, detail=e.reason)
            with factory() as s:
                node = file_index.get(s, gate.key(p))
                tp = node.thumb_path if node else None
                if tp and Path(tp).is_file():
                    return FileResponse(tp, media_type="image/webp")
                import os as _os

                made = make_thumb(
                    p, (node.media_kind if node else None) or "image",
                    Path(_os.path.expanduser(config.files.thumbs_dir)),
                    path_key=gate.key(p))
                if made is None:
                    raise HTTPException(status_code=404, detail="no thumbnail")
                # persist so this generate-on-miss happens exactly once
                if node is not None:
                    node.thumb_path = str(made)
                    s.commit()
            return FileResponse(str(made), media_type="image/webp")

        @app.post("/files/open")
        def files_open(body: FileOpenIn):
            with factory() as s:
                if body.path:
                    target = gate.resolve(body.path)
                else:
                    res = resolve_folder(body.phrase or "", s, gate, config.files)
                    if res.kind == "many":
                        raise HTTPException(status_code=409, detail={
                            "candidates": [pp.name for pp in res.candidates]})
                    if res.kind == "none":
                        raise HTTPException(status_code=404,
                                            detail="folder not found")
                    target = res.path
                try:
                    card = _open_folder(s, target, gate=gate,
                                        index=file_index, config=config.files,
                                        index_queue=app.state.index_queue)
                    s.commit()
                except AccessDenied as e:
                    raise HTTPException(status_code=400, detail=e.reason)
            return card.model_dump(mode="json")

        def _caption_out(res, token=None) -> CaptionOut:
            return CaptionOut(
                caption=res.caption,
                entities=[e.model_dump() for e in res.entities],
                gated=res.gated, reasons=res.gate_reasons, pending_token=token)

        @app.post("/files/caption", response_model=CaptionOut)
        def files_caption(body: CaptionIn):
            with factory() as s:
                try:
                    res = apply_caption(
                        s, gate.resolve(body.path), body.text, body.source,
                        gate=gate, index=file_index,
                        backend=orchestrator._backend,
                        embedder=orchestrator._embedder,
                        resolver_cfg=config.resolver,
                        owner_name=config.owner_name,
                        now=_local_now())
                except AccessDenied as e:
                    raise HTTPException(status_code=400, detail=e.reason)
                if res.gated:
                    tok = secrets.token_urlsafe(8)
                    app.state.caption_pending[tok] = res.pending
                    return _caption_out(res, tok)
                s.commit()
            return _caption_out(res)

        @app.post("/files/caption/confirm", response_model=CaptionOut)
        def files_caption_confirm(body: CaptionConfirmIn):
            pending = app.state.caption_pending.pop(body.pending_token, None)
            if pending is None:
                raise HTTPException(status_code=404, detail="unknown token")
            with factory() as s:
                res = apply_caption(
                    s, Path(pending.path), pending.text, pending.source,
                    gate=gate, index=file_index, backend=orchestrator._backend,
                    embedder=orchestrator._embedder,
                    resolver_cfg=config.resolver,
                    owner_name=config.owner_name,
                    now=_local_now(),
                    confirmed=True, extraction=pending.extraction)
                s.commit()
            return _caption_out(res)

    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        import asyncio
        import queue as _queue

        await sock.accept()
        try:
            while True:
                raw = await sock.receive_text()
                try:
                    body = UtteranceIn.model_validate_json(raw)
                except Exception as e:
                    await sock.send_json({"type": "error", "message": str(e)})
                    continue

                evq: _queue.Queue = _queue.Queue()
                task = asyncio.create_task(
                    asyncio.to_thread(_run, body,
                                      lambda s, d: evq.put_nowait((s, d)))
                )
                while True:
                    try:
                        stage, detail = evq.get_nowait()
                        await sock.send_json({"type": "progress",
                                              "stage": stage, "detail": detail})
                        continue
                    except _queue.Empty:
                        pass
                    if task.done():
                        break
                    await asyncio.sleep(0.05)
                while not evq.empty():
                    stage, detail = evq.get_nowait()
                    await sock.send_json({"type": "progress",
                                          "stage": stage, "detail": detail})
                try:
                    turn = task.result()
                except Exception:
                    # one failed turn must not kill the socket; the chat shows
                    # a calm line (the detail goes to the log, not the UI)
                    log.exception("chat turn failed")
                    await sock.send_json({
                        "type": "error",
                        "message": "Something went wrong on my side. Try that again in a moment.",
                    })
                    continue
                await sock.send_json({"type": "answer", **turn.model_dump()})
        except WebSocketDisconnect:
            return

    @app.websocket("/ws/wake")
    async def ws_wake(sock: WebSocket):
        """State + wake events out; {"type":"hold"|"release","reason":...} in.
        Holds belong to this socket, so a closed page frees the microphone."""
        import asyncio

        await sock.accept()
        svc = app.state.wake
        loop = asyncio.get_running_loop()
        out: asyncio.Queue = asyncio.Queue()
        owner = secrets.token_urlsafe(6)
        off = svc.subscribe(lambda ev: loop.call_soon_threadsafe(out.put_nowait, ev))
        await sock.send_json(svc.state())

        async def pump():
            while True:
                await sock.send_json(await out.get())

        task = asyncio.create_task(pump())
        try:
            while True:
                msg = await sock.receive_json()
                reason = str(msg.get("reason") or "")[:16]
                if msg.get("type") == "hold" and reason:
                    await asyncio.to_thread(svc.hold, owner, reason)
                elif msg.get("type") == "release" and reason:
                    await asyncio.to_thread(svc.release, owner, reason)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            task.cancel()
            off()
            await asyncio.to_thread(svc.drop_owner, owner)

    @app.websocket("/ws/transcribe")
    async def ws_transcribe(sock: WebSocket):
        """Local real-time STT. Client streams 16 kHz mono PCM16 as binary
        frames; a text frame '{"type":"end"}' (or disconnect) finishes.
        Server pushes {"type":"partial","text":...} as words firm up and one
        {"type":"final","text":...} at the end."""
        import asyncio

        await sock.accept()
        try:
            engine = app.state.voice.streamer()
            session = engine.session()
        except VoiceUnavailable as e:
            await sock.send_json({"type": "error", "message": e.reason})
            await sock.close()
            return
        warm = getattr(engine, "warm", None)
        if warm:                    # load the model while the first words are being said
            asyncio.create_task(asyncio.to_thread(_quiet, warm))

        heard_rms = [0.0]           # loudest chunk since the last report: the honest "audio is arriving" signal
        got = 0

        async def emit_partials():
            while True:
                await asyncio.sleep(0.4)
                try:
                    await sock.send_json({"type": "level", "rms": round(heard_rms[0], 4), "bytes": got})
                    heard_rms[0] = 0.0
                    text = await asyncio.to_thread(session.poll)
                except Exception as e:  # noqa: BLE001
                    await sock.send_json({"type": "error", "message": f"transcription failed: {e}"})
                    return
                if text:
                    await sock.send_json({"type": "partial", "text": text})

        pump = asyncio.create_task(emit_partials())
        limit = cancelled = False
        try:
            while True:
                msg = await sock.receive()
                if msg.get("type") == "websocket.disconnect":
                    cancelled = True        # gone without "end": nobody wants a result
                    break
                if (b := msg.get("bytes")) is not None:
                    got += len(b)
                    if got > MAX_STREAM_BYTES:      # memory-only buffer: cap it, answer what we have
                        limit = True
                        break
                    session.feed(b)
                    heard_rms[0] = max(heard_rms[0], _chunk_rms(b))
                elif (t := msg.get("text")) is not None:
                    if '"cancel"' in t:
                        cancelled = True
                        break
                    if '"end"' in t:
                        break
        except WebSocketDisconnect:
            cancelled = True
        finally:
            pump.cancel()
        if not cancelled:
            final, err = "", None
            try:
                final = await asyncio.to_thread(session.finish)
            except Exception as e:  # noqa: BLE001
                err = f"transcription failed: {e}"
                try:
                    await sock.send_json({"type": "error", "message": err})
                except Exception:  # noqa: BLE001
                    pass
            try:
                stats = None
                audio = getattr(session, "audio", None)
                if audio:
                    from io_assistant.transcribe.diagnose import analyze

                    raw, heard = await asyncio.to_thread(audio)
                    stats = analyze(raw)
                    _remember(raw, heard)
                await sock.send_json({"type": "final", "text": final, "stats": stats,
                                      "denoise": config.voice.denoise,
                                      **({"limit": True} if limit else {}), **({"failed": err} if err else {})})
            except Exception:  # noqa: BLE001
                pass
        try:
            await sock.close()
        except Exception:  # noqa: BLE001
            pass

    frontend = (
        Path(config.service.frontend_dir)
        if config.service.frontend_dir
        else Path(__file__).resolve().parents[2] / "frontend"
    )
    if frontend.is_dir():
        class _NoCacheStatic(StaticFiles):
            # local-first desktop app: assets must always reflect the current
            # build, never a stale browser cache.
            def is_not_modified(self, response_headers, request_headers):
                return False

            async def get_response(self, path, scope):
                resp = await super().get_response(path, scope)
                for h in ("etag", "last-modified"):
                    if h in resp.headers:
                        del resp.headers[h]
                resp.headers["cache-control"] = "no-store, must-revalidate"
                resp.headers["pragma"] = "no-cache"
                return resp

        app.mount(
            "/app",
            _NoCacheStatic(directory=str(frontend), html=True),
            name="frontend",
        )

    return app
