"""Answer a question about the user's mail with a small read-only tool loop.

Python seeds the first search from the parsed request (deterministic), then
the model may `search_mail` (validated fields → `build_query`, never a raw
query) or `read_mail` (only an id a search in this run returned). Budgets
are Python's; at the step limit the model must answer without tools. If no
search found any mail at all, the reply is a template, not the model's guess.
Nothing is stored; bodies live only in this run's transcript."""
from __future__ import annotations

import datetime as dt

from io_assistant.agent.tools import Param, ToolArgError, ToolSpec, validate_args
from io_assistant.mail.client import MailMeta, MailQuery, build_query
from io_assistant.progress import emit as _emit

SEARCH = ToolSpec(
    "search_mail", "Search the user's Gmail. Returns up to 10 emails, newest first: "
                   "id, date, sender, subject, snippet.", "read", {
        "sender": Param("string", "a name or address the email is from", required=False),
        "words": Param("string", "words that appear in the email", required=False),
        "unread": Param("string", "'yes' for unread mail only", required=False),
        "days": Param("integer", "only mail from the last N days", required=False),
    })
READ = ToolSpec("read_mail", "Open one email by its id (from search results) and read its text.",
                "read", {"id": Param("string", "the email id from a search result")})
TOOLS = [SEARCH, READ]
NOT_FOUND = "I couldn't find any email that answers that."
_FORCE = "You're out of steps. Answer now from the emails you have seen, without tools."
SEARCH_N, READ_CAP = 10, 4000


def _lines(found: list[MailMeta]) -> str:
    if not found:
        return "(no emails found)"
    return "\n".join(
        f"- id={x.id} | {dt.datetime.fromtimestamp(x.date_ms / 1000):%Y-%m-%d} | "
        f"{x.who} <{x.sender_addr}> | {x.subject} | {x.snippet[:160]}" for x in found)


class MailQuestion:
    def __init__(self, client, backend, *, today: dt.date, max_steps: int = 6, max_reads: int = 5):
        self._c, self._b = client, backend
        self._today, self._max_steps, self._max_reads = today, max_steps, max_reads
        self._known: dict[str, MailMeta] = {}
        self._reads = 0
        self._done: set[str] = set()

    @property
    def seen_ids(self) -> list[str]:
        return list(self._known)

    def _search(self, q: MailQuery) -> list[MailMeta]:
        found = self._c.search(q, SEARCH_N)
        self._known.update({x.id: x for x in found})
        return found

    def _seed(self, q: MailQuery) -> tuple[str, list[MailMeta]]:
        tries = [q]
        if q.sender and q.words:
            tries += [MailQuery(sender=q.sender, unread=q.unread, after=q.after, before=q.before),
                      MailQuery(words=list(q.words), after=q.after, before=q.before)]
        for t in tries:
            found = self._search(t)
            if found:
                return build_query(t), found
        return build_query(q), []

    def _run(self, name: str, args: dict) -> str:
        spec = next((t for t in TOOLS if t.name == name), None)
        if spec is None:
            return f"error: unknown tool {name}"
        try:
            a = validate_args(spec, args)
        except ToolArgError as e:
            return f"error: {e}"
        try:
            if name == "search_mail":
                days = a.get("days")
                q = MailQuery(sender=a.get("sender"), words=[a["words"]] if a.get("words") else [],
                              unread=str(a.get("unread", "")).lower() in ("yes", "true", "1"),
                              after=self._today - dt.timedelta(days=max(1, min(days, 3650)))
                              if days else None)
                _emit("Searching your mail", build_query(q))
                return _lines(self._search(q))
            m = self._known.get(a["id"])
            if m is None:
                return "error: that id isn't from a search result; search first"
            if self._reads >= self._max_reads:
                return "error: read limit reached; answer from what you have"
            self._reads += 1
            _emit("Reading your mail", m.subject)
            return (f"From: {m.who} <{m.sender_addr}>\nSubject: {m.subject}\n"
                    f"Date: {dt.datetime.fromtimestamp(m.date_ms / 1000):%Y-%m-%d %H:%M}\n\n"
                    + self._c.body(m.id)[:READ_CAP])
        except Exception as e:  # noqa: BLE001 — Gmail hiccup: the model may try something else
            return f"error: {e}"

    def answer(self, question: str, seed: MailQuery) -> str:
        from io_assistant.prompts import load_prompt

        query, found = self._seed(seed)
        messages = [
            {"role": "system", "content": load_prompt("mail_agent.txt")},
            {"role": "user", "content":
                f"Today is {self._today:%A %Y-%m-%d}.\nQuestion: {question}\n\n"
                f"Search ({query or 'recent mail'}):\n{_lines(found)}"},
        ]
        text = None
        for _ in range(self._max_steps):
            turn = self._b.agent_step(messages, TOOLS)
            messages.append({"role": "assistant", "content": turn.text or "",
                             "tool_calls": list(turn.tool_calls)})
            if not turn.tool_calls:
                text = (turn.text or "").strip()
                break
            for c in turn.tool_calls:
                key = f"{c.name}:{sorted((c.args or {}).items())}"
                out = ("error: you already ran that; use the earlier result"
                       if key in self._done else self._run(c.name, c.args or {}))
                self._done.add(key)
                messages.append({"role": "tool", "tool_call_id": c.id, "name": c.name,
                                 "content": out})
        if text is None:
            messages.append({"role": "user", "content": _FORCE})
            text = (self._b.agent_step(messages, []).text or "").strip()
        if not self._known:
            return NOT_FOUND
        return text or NOT_FOUND
