from __future__ import annotations

import http.client
import json
import os
import socket
import threading
from urllib.parse import urlsplit
from datetime import datetime

import httpx

from io_assistant import cancel
from io_assistant.config import Config
from io_assistant.models_domain import AnswerShape, ExtractionResult, Intent
from io_assistant.extract.schema import SCHEMA_JSON, FEWSHOT  # Task 8 provides these

from io_assistant.backend.interface import (  # single shared class
    BackendParseError,
    parse_split,
    ModelCallPreempted,
    render_context,
)

__all__ = ["LocalBackend", "LocalBackendError", "BackendParseError", "NAME_LABELS"]

NAME_LABELS = ("person", "place", "thing", "organisation", "other")


class LocalBackendError(Exception):
    pass


_INTENTS = {"STORE": "store", "QUERY": "query", "FILE": "file", "UNKNOWN": "unknown"}


def _load_prompt(name: str) -> str:
    from io_assistant.prompts import load_prompt

    return load_prompt(name)   # voiced prompts carry the persona


def _resolve_threads(n: int) -> int:
    if n and n > 0:
        return n
    return max(1, (os.cpu_count() or 4) - 2)


class LocalBackend:
    def __init__(self, config: Config, *, model: str | None = None):
        self._url = config.backend.ollama_url.rstrip("/") + "/api/chat"
        self._model = model or config.backend.instruct_model
        # A second model (the import model) is let go quickly so the chat
        # model gets the GPU back; only one model is loaded at a time.
        self._keep_alive = (config.backend.ollama_keep_alive
                            if self._model == config.backend.instruct_model else "30s")
        self._num_thread = _resolve_threads(config.backend.num_thread)
        # ONE context size for every call: Ollama reloads the model whenever
        # num_ctx changes, so planner and agent calls must agree (~4 s each).
        self._agent_ctx = config.agent.num_ctx
        self._interrupt = None

    def set_interrupt(self, fn) -> None:
        """Background use (the import worker): `fn()` is polled while a call
        streams; when it turns true the request is closed — Ollama stops
        generating on disconnect — and ModelCallPreempted is raised, so a chat
        turn gets the model at once instead of after the whole batch."""
        self._interrupt = fn

    def _post_chat(self, body: dict, timeout: float) -> dict:
        tok = cancel.current.get()
        if tok is not None:
            tok.check()                     # a stopped turn never starts another call
        if self._interrupt is None and tok is None:
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(self._url, json=body)
                resp.raise_for_status()
                return resp.json()
        body = {**body, "stream": True}
        parts: list[str] = []
        tool_calls: list = []
        last: dict = {}

        def stopped() -> bool:
            return bool((self._interrupt is not None and self._interrupt())
                        or (tok is not None and tok.is_set()))

        def gone(msg: str):                 # a Stop wins over a background preempt
            return cancel.TurnCancelled() if tok is not None and tok.is_set() \
                else ModelCallPreempted(msg)

        if stopped():
            raise gone("a chat turn is running")
        # Plain http.client so a watcher thread can shut the socket down the
        # moment `interrupt` turns true: that wakes a read blocked on a silent
        # prompt evaluation (the first ~0.3-1 s, no stream line to poll) and
        # Ollama, seeing the disconnect, stops. Waiting for the next line would
        # let the background call hold the one-request-at-a-time model while a
        # chat turn queues behind it.
        u = urlsplit(self._url)
        conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
        done, preempted = threading.Event(), threading.Event()

        def watch():
            while not done.wait(0.01):
                if stopped():
                    preempted.set()
                    try:
                        if conn.sock is not None:
                            conn.sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return

        threading.Thread(target=watch, name="preempt-watch", daemon=True).start()
        try:
            conn.request("POST", u.path or "/", json.dumps(body),
                         {"Content-Type": "application/json"})
            resp = conn.getresponse()
            if resp.status >= 400:
                raise httpx.HTTPError(f"HTTP {resp.status}")
            while True:
                line = resp.readline()
                if not line:
                    break
                if preempted.is_set() or stopped():
                    raise gone("a chat turn started")
                if not line.strip():
                    continue
                last = json.loads(line)
                msg = last.get("message") or {}
                parts.append(msg.get("content") or "")
                tool_calls += msg.get("tool_calls") or []
            if preempted.is_set():          # the watcher cut the stream: EOF, not "done"
                raise gone("a chat turn started")
        except (ModelCallPreempted, cancel.TurnCancelled):
            raise
        except (OSError, http.client.HTTPException, ValueError) as e:
            if preempted.is_set():
                raise gone("a chat turn started") from e
            if isinstance(e, ValueError):
                raise
            raise httpx.HTTPError(str(e)) from e
        finally:
            done.set()
            conn.close()
        message = {"role": "assistant", "content": "".join(parts)}
        if tool_calls:
            message["tool_calls"] = tool_calls
        return {**last, "message": message}

    def _options(self) -> dict:
        # temperature 0 + a fixed seed: the same prompt gives the same answer
        return {"num_thread": self._num_thread, "temperature": 0, "seed": 7,
                "num_ctx": self._agent_ctx}

    def _post(self, body: dict, timeout: float = 120) -> dict:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(self._url, json=body)
            resp.raise_for_status()
            return resp.json()

    def warm(self) -> None:
        """Load the model now (launch), with the shared options, so the first
        message doesn't pay the load. Released by keep_alive / release()."""
        try:
            self._post({"model": self._model, "messages": [], "stream": False,
                        "keep_alive": self._keep_alive, "options": self._options()},
                       timeout=180)
        except httpx.HTTPError as e:
            raise LocalBackendError(f"couldn't load {self._model}: {e}") from e

    def release(self) -> None:
        """Unload the model (IO closing): the GPU/RAM is free again at once."""
        try:
            self._post({"model": self._model, "messages": [], "stream": False,
                        "keep_alive": 0}, timeout=10)
        except httpx.HTTPError:
            pass

    def _chat(self, system: str, user: str, *, json_mode: bool | dict) -> str:
        body = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "keep_alive": self._keep_alive,
            "think": False,   # hybrid (Qwen3) models: no hidden reasoning pass
            "options": self._options(),
        }
        if isinstance(json_mode, dict):
            body["format"] = json_mode        # a JSON schema: Ollama decodes to it exactly
        elif json_mode:
            body["format"] = "json"
        try:
            data = self._post_chat(body, 120)
        except (httpx.HTTPError, json.JSONDecodeError) as e:
            raise LocalBackendError(f"ollama chat failed: {e}") from e
        try:
            return data["message"]["content"]
        except (KeyError, TypeError) as e:
            raise LocalBackendError(
                f"ollama chat returned an unexpected body: {data!r}"
            ) from e

    def complete(self, system: str, user: str, *, json_mode: bool = False) -> str:
        """One plain chat call for an already-rendered prompt: the paired
        phone's decide / plan / phrase / acknowledge turns (POST
        /phone/complete). Same model, options and keep_alive as every call."""
        return self._chat(system, user, json_mode=json_mode)

    def agent_step(self, messages: list[dict], tools: list) -> "AgentTurn":
        """One round of the agent loop via Ollama native tool calling."""
        from io_assistant.agent.wire import parse_ollama

        return parse_ollama(self.agent_message(messages, tools), {t.name for t in tools})

    def agent_message(self, messages: list[dict], tools: list) -> dict:
        """The raw Ollama reply message for one agent round (the benchmark
        parses it both with and without tool-call repair)."""
        from io_assistant.agent.wire import ollama_messages, ollama_tools

        body = {
            "model": self._model,
            "messages": ollama_messages(messages),
            "stream": False,
            "keep_alive": self._keep_alive,
            "think": False,
            "options": self._options(),
        }
        if tools:
            body["tools"] = ollama_tools(tools)
        try:
            data = self._post_chat(body, 300)
        except httpx.HTTPError as e:
            raise LocalBackendError(f"ollama chat failed: {e}") from e
        message = data.get("message") if isinstance(data, dict) else None
        if not isinstance(message, dict):
            raise LocalBackendError(f"ollama chat returned an unexpected body: {data!r}")
        return message

    def route(self, utterance: str, *, context: str | None = None) -> Intent:
        out = self._chat(
            "You are a precise classifier.",
            _load_prompt("route.txt").format(
                context=render_context(context), utterance=utterance
            ),
            json_mode=False,
        )
        token = out.strip().upper().split()[0] if out.strip() else ""
        return _INTENTS.get(token, "unknown")

    def extract(self, utterance: str, now: datetime, *, context: str | None = None) -> ExtractionResult:
        prompt = _load_prompt("extract.txt").format(
            schema=SCHEMA_JSON,
            examples=FEWSHOT,
            context=render_context(context),
            now=now.isoformat(),
            utterance=utterance,
        )
        out = self._chat(
            "You are an information-extraction function. For the single INPUT "
            "sentence, output ONE JSON object about THAT sentence only. Never "
            "copy the examples. Output JSON only.",
            prompt, json_mode=True
        )
        try:
            return ExtractionResult.model_validate_json(out)
        except Exception as e:
            raise BackendParseError(str(e)) from e

    def label_names(self, names: list[str], text: str) -> dict[str, str]:
        """Label each name (found by code, importer/names.py) as one of
        NAME_LABELS. The output schema lists exactly these names, each with
        that enum, so the model can't add, drop or rename one. Anything off
        the list is ignored; an unknown label becomes "other"."""
        if not names:
            return {}
        schema = {
            "type": "object",
            "properties": {n: {"type": "string", "enum": list(NAME_LABELS)} for n in names},
            "required": list(names),
            "additionalProperties": False,
        }
        out = self._chat(
            "You label names found in a text. Output one JSON object only.",
            _load_prompt("label_names.txt").format(
                text=text, names="\n".join(f"- {n}" for n in names)),
            json_mode=schema,
        )
        try:
            data = json.loads(out)
        except (json.JSONDecodeError, TypeError) as e:
            raise BackendParseError(str(e)) from e
        if not isinstance(data, dict):
            raise BackendParseError(f"labels are not an object: {out!r}")
        return {n: (data.get(n) if data.get(n) in NAME_LABELS else "other")
                for n in names if n in data}

    def plan(
        self, question: str, now: datetime, *, context: str | None = None
    ) -> dict:
        out = self._chat(
            "You convert a question into a retrieval plan. Output one JSON "
            "object and nothing else.",
            _load_prompt("plan.txt").format(
                context=render_context(context),
                now=now.isoformat(), question=question,
            ),
            json_mode=True,
        )
        try:
            data = json.loads(out)
        except (json.JSONDecodeError, TypeError) as e:
            raise BackendParseError(str(e)) from e
        if not isinstance(data, dict):
            raise BackendParseError(f"plan is not an object: {out!r}")
        return data

    def split_message(self, text: str) -> list[str]:
        out = self._chat(
            "You split a message into self-contained parts. Output one JSON object and nothing else.",
            _load_prompt("split.txt").replace("{message}", text),
            json_mode=True,
        )
        return parse_split(out)

    def propose_theme(self, request: str, planet: str, current: dict,
                      presets: list[str]) -> dict:
        """A *proposed* galaxy-theme patch; io_assistant.galaxy.themes.clamp_patch
        validates every value before anything is applied."""
        out = self._chat(
            "You propose a visual theme change. Output one JSON object and nothing else.",
            _load_prompt("theme.txt").format(
                presets=", ".join(presets), planet=planet,
                current=json.dumps(current), request=request,
            ),
            json_mode=True,
        )
        try:
            data = json.loads(out)
        except (json.JSONDecodeError, TypeError) as e:
            raise BackendParseError(str(e)) from e
        if not isinstance(data, dict):
            raise BackendParseError(f"theme is not an object: {out!r}")
        return data

    def phrase(
        self, question: str, rows: list[dict], shape: AnswerShape,
        *, context: str | None = None,
    ) -> str:
        return self._chat(
            "You answer strictly from the provided rows.",
            _load_prompt("respond.txt").format(
                context=render_context(context),
                question=question,
                rows=json.dumps(rows, default=str),
                shape=shape,
            ),
            json_mode=False,
        )

    def acknowledge(self, facts: str, *, context: str | None = None) -> str:
        return self._chat(
            "You confirm saved items as a calm personal assistant.",
            _load_prompt("acknowledge.txt").format(
                context=render_context(context), facts=facts
            ),
            json_mode=False,
        ).strip()

    def summarize_chat(self, gist: str, turns: str) -> str:
        return self._chat(
            "You keep a very short running summary of a conversation.",
            _load_prompt("summarize_chat.txt").format(gist=gist or "(none yet)", turns=turns),
            json_mode=False,
        ).strip()

    def explain(self, question: str, *, context: str | None = None) -> str:
        return self._chat(
            "You explain how to do things on a computer, briefly and exactly.",
            _load_prompt("explain.txt").format(
                context=render_context(context), question=question
            ),
            json_mode=False,
        ).strip()

    def summarize_file(self, title: str, head_text: str, *,
                       mime: str | None = None) -> dict:
        out = self._chat(
            "You summarise a file into one JSON object. Output JSON only.",
            _load_prompt("file_summary.txt").format(
                title=title or "(untitled)", mime=mime or "unknown",
                head=head_text[:6000],
            ),
            json_mode=True,
        )
        try:
            data = json.loads(out)
        except (json.JSONDecodeError, TypeError) as e:
            raise BackendParseError(str(e)) from e
        if not isinstance(data, dict):
            raise BackendParseError(f"summary is not an object: {out!r}")
        return {
            "summary": str(data.get("summary") or "")[:400],
            "names": [str(x) for x in (data.get("names") or []) if str(x).strip()],
            "references": [str(x) for x in (data.get("references") or []) if str(x).strip()],
        }

    def answer_from_files(self, question: str, files: list[dict], shape: str,
                          *, context: str | None = None) -> str:
        blocks = []
        for f in files:
            ex = "\n".join(f"  - {e}" for e in f.get("excerpts", []))
            blocks.append(
                f"[{f.get('path')}] {f.get('title') or ''}\n"
                f"  summary: {f.get('summary') or ''}\n{ex}"
            )
        return self._chat(
            "You answer strictly from the provided files.",
            _load_prompt("file_answer.txt").format(
                context=render_context(context), question=question,
                files="\n\n".join(blocks), shape=shape,
            ),
            json_mode=False,
        ).strip()

    def compose_mail(self, instruction: str, *, to_name: str,
                     reply_to: dict | None) -> dict:
        from io_assistant.mail.model import compose_prompt, parse_composed

        return parse_composed(self._chat(
            "You write short emails for the user. Output JSON only.",
            compose_prompt(_load_prompt, instruction, to_name, reply_to), json_mode=True))

    def summarize_mail(self, question: str, messages: list[dict]) -> str:
        from io_assistant.mail.model import summary_prompt

        return self._chat("You answer strictly from the provided emails.",
                          summary_prompt(_load_prompt, question, messages),
                          json_mode=False).strip()
