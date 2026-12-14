"""Prompt building + output parsing shared by every backend's two mail calls.
The model writes text only; who it goes to, the subject of a reply, and
whether it is sent are decided in Python (mail/turn.py)."""
from __future__ import annotations

import json

from io_assistant.backend.interface import BackendParseError
from io_assistant.mail.client import BODY_CAP

SUBJECT_CAP, BODY_OUT_CAP = 150, 4000


def compose_prompt(load, instruction: str, to_name: str, reply_to: dict | None) -> str:
    reply = ""
    if reply_to:
        reply = (f"This is a reply to {reply_to.get('from', '')}'s email "
                 f"\"{reply_to.get('subject', '')}\":\n---\n{(reply_to.get('body') or '')[:2000]}\n---\n")
    return load("mail_compose.txt").format(to_name=to_name or "(not named)", reply=reply,
                                           instruction=instruction)


def summary_prompt(load, question: str, messages: list[dict]) -> str:
    blocks = [f"[{i}] From: {m.get('from', '')} | Subject: {m.get('subject', '')} | {m.get('date', '')}\n"
              f"{(m.get('body') or m.get('snippet') or '')[:BODY_CAP]}"
              for i, m in enumerate(messages, 1)]
    return load("mail_summary.txt").format(question=question, emails="\n\n".join(blocks))


def parse_composed(out: str) -> dict:
    out = (out or "").strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    if "{" in out and "}" in out:
        out = out[out.index("{"): out.rindex("}") + 1]
    try:
        data = json.loads(out)
    except (json.JSONDecodeError, TypeError) as e:
        raise BackendParseError(str(e)) from e
    if not isinstance(data, dict):
        raise BackendParseError(f"compose output is not an object: {out!r}")
    subject = " ".join(str(data.get("subject") or "").split())[:SUBJECT_CAP]
    body = str(data.get("body") or "").strip()[:BODY_OUT_CAP]
    if not body:
        raise BackendParseError("compose output has no body")
    return {"subject": subject, "body": body}
