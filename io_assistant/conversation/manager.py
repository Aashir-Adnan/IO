"""Per-chat managed context: running summary + recent turns + pending question.

Each conversation owns one ``conversation_contexts`` row; nothing is shared
between chats (every query is keyed by the conversation id). The model sees
``ManagedContext``: the running summary of everything older than the verbatim
window plus the last few turns, trimmed to a per-call-type budget
(budgets.py). ``ManagedContext`` *is* a ``str`` (the default, "respond"
rendering), so every caller that takes ``history: str`` keeps working;
``for_call(history, "plan")`` picks the smaller/larger rendering where it
matters.

The deterministic fold (summary.py) is cheap enough to run inline (a few
regexes over a handful of turns, one row update), so ``context()`` always
catches up first: a turn never depends on a background thread having run.
"""
from __future__ import annotations

import datetime as dt
import time

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from io_assistant.conversation.budgets import BUDGETS, WINDOW, Budget, budget_for
from io_assistant.conversation.context import Turn, format_context
from io_assistant.conversation.pending import PendingQuestion
from io_assistant.conversation.summary import ChatSummary, fold, render
from io_assistant.db import models as m

__all__ = ["ContextManager", "ManagedContext", "for_call", "render_context_for"]


def render_context_for(summary: ChatSummary, gist: str, turns: list[Turn],
                       budget: Budget) -> str:
    """Summary block + recent turns, within `budget.total` characters."""
    block = render(summary, gist, budget)
    head = f"Earlier in this chat:\n{block}\n\nLatest turns:\n" if block else ""
    room = max(budget.total - len(head), 160)
    recent = format_context(turns[-budget.turns:] if budget.turns else [],
                            max_chars=room)
    if not recent:
        return head.rstrip("\n:").replace("\n\nLatest turns", "") if block else ""
    return head + recent


class ManagedContext(str):
    """The chat context as text (the "respond" rendering) that can also render
    itself for another call type."""

    summary: ChatSummary
    gist: str
    turns: list[Turn]

    def __new__(cls, summary: ChatSummary, gist: str, turns: list[Turn]):
        obj = super().__new__(cls, render_context_for(summary, gist, turns,
                                                      BUDGETS["respond"]))
        obj.summary, obj.gist, obj.turns = summary, gist, turns
        return obj

    def for_call(self, call: str) -> str:
        return render_context_for(self.summary, self.gist, self.turns, budget_for(call))


def for_call(history, call: str):
    """`history` rendered for `call` ("route"/"extract"/"plan"/"respond"/
    "agent"); a plain string (CLI, tests, the phone path) is returned as is."""
    f = getattr(history, "for_call", None)
    return f(call) if f is not None else history


class ContextManager:
    def __init__(self, session_factory, *, pending_ttl_s: int = 600, window: int = WINDOW):
        self._sf = session_factory
        self._ttl = pending_ttl_s
        self._window = window

    # --- row ------------------------------------------------------------
    def _row(self, s, conv_id: int, *, lock: bool = False) -> m.ConversationContext:
        s.execute(pg_insert(m.ConversationContext)
                  .values(conversation_id=conv_id).on_conflict_do_nothing())
        q = select(m.ConversationContext).where(
            m.ConversationContext.conversation_id == conv_id)
        if lock:
            q = q.with_for_update()
        row = s.execute(q).scalar_one()
        return row

    # --- summary --------------------------------------------------------
    def catch_up(self, conv_id: int) -> bool:
        """Fold every message older than the verbatim window into the summary
        (deterministic, no model). True when something was folded."""
        with self._sf() as s:
            cutoff = s.execute(
                select(m.Message.id).where(m.Message.conversation_id == conv_id)
                .order_by(m.Message.id.desc()).offset(self._window).limit(1)
            ).scalar_one_or_none()
            if cutoff is None:
                return False
            row = self._row(s, conv_id, lock=True)
            if cutoff <= row.covered_through:
                s.commit()
                return False
            msgs = s.execute(
                select(m.Message.role, m.Message.text, m.Message.kind)
                .where(m.Message.conversation_id == conv_id,
                       m.Message.id > row.covered_through, m.Message.id <= cutoff)
                .order_by(m.Message.id)
            ).all()
            summ = fold(ChatSummary.from_json(row.summary),
                        [{"role": r, "text": t, "kind": k} for r, t, k in msgs])
            row.summary = summ.to_json()
            row.covered_through = cutoff
            s.commit()
            return True

    def state(self, conv_id: int) -> tuple[ChatSummary, str, int, int]:
        with self._sf() as s:
            row = s.get(m.ConversationContext, conv_id)
            if row is None:
                return ChatSummary(), "", 0, 0
            return (ChatSummary.from_json(row.summary), row.gist,
                    row.covered_through, row.gist_through)

    def context(self, conv_id: int) -> ManagedContext:
        """This chat's context for the model: summary + last turns."""
        self.catch_up(conv_id)
        summ, gist, _, _ = self.state(conv_id)
        with self._sf() as s:
            rows = s.execute(
                select(m.Message.role, m.Message.text)
                .where(m.Message.conversation_id == conv_id)
                .order_by(m.Message.id.desc()).limit(self._window)
            ).all()
        return ManagedContext(summ, gist, [Turn(r, t) for r, t in reversed(rows)])

    def set_gist(self, conv_id: int, gist: str, through: int) -> None:
        with self._sf() as s:
            row = self._row(s, conv_id, lock=True)
            if through > row.gist_through:
                row.gist, row.gist_through = gist.strip(), through
            s.commit()

    def note(self, conv_id: int, text: str, key: str = "decided") -> None:
        """Record a structured fact straight into the summary (a choice IO
        acted on, a folder it opened) — the "what IO did / decisions" that
        the plain turn text only implies."""
        from io_assistant.conversation.summary import _CAPS, _push, _clip
        with self._sf() as s:
            row = self._row(s, conv_id, lock=True)
            summ = ChatSummary.from_json(row.summary)
            _push(getattr(summ, key), _clip(text, 120), _CAPS[key])
            row.summary = summ.to_json()
            s.commit()

    # --- pending question -------------------------------------------------
    def set_pending(self, conv_id: int, pq: PendingQuestion | None) -> None:
        with self._sf() as s:
            row = self._row(s, conv_id, lock=True)
            if pq is None:
                row.pending, row.pending_expires_at = None, None
            else:
                pq.ttl_s = pq.ttl_s or self._ttl
                row.pending = pq.to_json()
                row.pending_expires_at = dt.datetime.fromtimestamp(
                    pq.asked_at + pq.ttl_s, dt.timezone.utc)
            s.commit()

    def pending(self, conv_id: int) -> PendingQuestion | None:
        """The live pending question of this chat (an expired one is dropped)."""
        with self._sf() as s:
            row = s.get(m.ConversationContext, conv_id)
            if row is None or not row.pending:
                return None
            pq = PendingQuestion.from_json(row.pending)
        if pq.expired(time.time()):
            self.set_pending(conv_id, None)
            return None
        return pq
