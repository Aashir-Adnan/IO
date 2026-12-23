from __future__ import annotations

from sqlalchemy import func, select

from io_assistant.conversation.context import Turn
from io_assistant.db import models as m

__all__ = ["ConversationStore"]


class ConversationStore:
    def __init__(self, session_factory):
        self._sf = session_factory

    def create(self) -> int:
        with self._sf() as s:
            conv = m.Conversation()
            s.add(conv)
            s.commit()
            return conv.id

    def fresh(self) -> int:
        """A conversation for "New chat": an existing one with no messages yet
        is reused (and made the active one) rather than piling up empties."""
        with self._sf() as s:
            empty = s.execute(
                select(m.Conversation)
                .where(m.Conversation.title.is_(None))
                .where(~select(m.Message.id)
                       .where(m.Message.conversation_id == m.Conversation.id)
                       .exists())
                .order_by(m.Conversation.last_at.desc(), m.Conversation.id.desc())
                .limit(1)
            ).scalar_one_or_none()
            if empty is None:
                empty = m.Conversation()
                s.add(empty)
            else:
                empty.last_at = func.now()
            s.commit()
            return empty.id

    def active_id(self) -> int | None:
        with self._sf() as s:
            return s.execute(
                select(m.Conversation.id)
                .order_by(m.Conversation.last_at.desc(), m.Conversation.id.desc())
                .limit(1)
            ).scalar_one_or_none()

    def resumable(self, idle_min: float | None = None) -> int | None:
        """The latest conversation (an empty "New chat" counts), unless it has
        been idle longer than `idle_min`."""
        cid = self.active_id()
        if cid is not None and idle_min is not None:
            with self._sf() as s:
                last = s.get(m.Conversation, cid).last_at
                age = s.execute(select(func.now() - last)).scalar_one()
            if age.total_seconds() > idle_min * 60:
                return None
        return cid

    def ensure_active(self, idle_min: float | None = None) -> int:
        """The latest conversation, or a new one. With `idle_min`, a latest
        conversation untouched for longer than that is left in history and a
        fresh one starts (so every message doesn't pile into one thread)."""
        return self.resumable(idle_min) or self.create()

    def title(self, conv_id: int) -> str | None:
        with self._sf() as s:
            conv = s.get(m.Conversation, conv_id)
            return conv.title if conv is not None else None

    def append(
        self, conv_id, role, text, *, kind=None, intent=None,
        source="text", utterance_id=None, audio_ms=None,
    ) -> int:
        with self._sf() as s:
            conv = s.get(m.Conversation, conv_id)
            if conv is None:
                raise ValueError(f"no conversation {conv_id}")
            msg = m.Message(
                conversation_id=conv_id, role=role, text=text, kind=kind,
                intent=intent, source=source, utterance_id=utterance_id,
                audio_ms=audio_ms,
            )
            s.add(msg)
            conv.last_at = func.now()
            if role == "user" and conv.title is None:
                conv.title = text.strip()[:80]
            s.commit()
            return msg.id

    def recent_turns(self, conv_id, n: int = 6) -> list[Turn]:
        with self._sf() as s:
            rows = s.execute(
                select(m.Message.role, m.Message.text)
                .where(m.Message.conversation_id == conv_id)
                .order_by(m.Message.created_at.desc(), m.Message.id.desc())
                .limit(n)
            ).all()
        return [Turn(role=r, text=t) for r, t in reversed(rows)]

    def history(self, conv_id, *, before_id=None, limit: int = 50) -> list[dict]:
        with self._sf() as s:
            stmt = select(m.Message).where(m.Message.conversation_id == conv_id)
            if before_id is not None:
                stmt = stmt.where(m.Message.id < before_id)
            stmt = stmt.order_by(m.Message.id.desc()).limit(limit)
            rows = s.execute(stmt).scalars().all()
        return [
            {
                "id": r.id, "role": r.role, "text": r.text, "kind": r.kind,
                "intent": r.intent, "source": r.source,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]

    def list_conversations(self, limit: int = 40) -> list[dict]:
        with self._sf() as s:
            rows = s.execute(
                select(
                    m.Conversation.id, m.Conversation.title, m.Conversation.last_at,
                    func.count(m.Message.id),
                )
                # an inner join: a conversation with no messages (a "New
                # chat" nobody wrote in yet) is not shown in the history
                .join(m.Message, m.Message.conversation_id == m.Conversation.id)
                .group_by(m.Conversation.id)
                .order_by(m.Conversation.last_at.desc())
                .limit(limit)
            ).all()
        return [
            {"id": i, "title": t, "last_at": la.isoformat(), "message_count": c}
            for i, t, la, c in rows
        ]
