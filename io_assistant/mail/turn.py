"""One chat turn about mail: deterministic lookups + templated replies.

The model is called in `_compose` (an email's text), `_summarize` (message
bodies → a summary) and `_ask` (the read-only question loop, mail/agent.py). Sending, archiving and mark-read are proposed as
a `PendingMail` the user must Allow; the approved draft is held server-side
and re-checked (digest, expiry) before it goes out. Drafts are saved without a
gate and the reply says nothing was sent. Nothing here touches IO's database."""
from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass, field

import os
from pathlib import Path

from io_assistant import cancel
from io_assistant.backend.interface import BackendParseError
from io_assistant.mail import attachments as att
from io_assistant.mail.client import Draft, MailMeta, MailQuery
from io_assistant.mail.intent import MailIntent
from io_assistant.mail.recipients import addresses_in, check

APPROVAL_TTL_S = 15 * 60
LIST_MAX, SUMMARY_MAX, CHANGE_MAX = 8, 8, 25
ATT_MAILS, ATT_FILES, SEND_FILES = 10, 20, 5

UNAVAILABLE = {
    "not_set_up": ("Gmail isn't set up yet: IO needs your Google OAuth client in "
                   "config.local.toml (see Account → Settings → Account & sync)."),
    "not_connected": "Gmail isn't connected. Connect it in Account → Settings → Account & sync.",
    "reconnect": ("Gmail needs reconnecting before I can read or send mail: "
                  "Account → Settings → Account & sync → Reconnect Gmail."),
    "expired": ("Google ended IO's Gmail access (it expired or was revoked), so I can't read "
                "or send mail. Reconnect Gmail below. (A consent screen left in \"Testing\" "
                "makes Google do this every 7 days.)"),
}


def unavailable(e) -> "MailReply":
    """The reply for a MailUnavailable: its words plus a Connect/Reconnect card."""
    from io_assistant.connect import connect_card

    text = UNAVAILABLE["expired"] if e.why == "expired" else UNAVAILABLE.get(e.reason, UNAVAILABLE["not_connected"])
    state = e.reason if e.reason in ("not_set_up", "reconnect") else "not_connected"
    return MailReply(text, "error", cards=[connect_card("gmail", state, e.why)])


@dataclass
class PendingMail:
    kind: str                                  # send | archive | mark_read
    draft: Draft | None = None
    digest: str = ""
    ids: list[str] = field(default_factory=list)
    label: str = ""                            # "1 email from Sana"
    created: float = field(default_factory=time.monotonic)


@dataclass
class MailReply:
    message: str
    kind: str = "answer"                       # answer | gate | error
    pending: PendingMail | None = None
    cards: list[dict] = field(default_factory=list)   # MailFilesCard fields


class _DefaultFiles:
    """Used until the orchestrator wires real folder/file resolvers (gate-checked)."""
    default_dir = Path(os.path.expanduser(att.DEFAULT_DIR))

    def folder(self, phrase):
        return None, f"I couldn't find a folder called {phrase}."

    def file(self, phrase):
        return None, f"I couldn't find a file called {phrase}."


def _short(p) -> str:
    s = str(p)
    home = os.path.expanduser("~")
    return "~" + s[len(home):] if s == home or s.startswith(home + os.sep) else s


def _n(k: int, word: str = "email") -> str:
    return f"{k} {word}{'' if k == 1 else 's'}"


def _date(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000).strftime("%b %-d") if ms else ""


def _line(x: MailMeta) -> str:
    return f"- **{x.subject}**, {x.who}{', ' + _date(x.date_ms) if x.date_ms else ''}"


def _scope(i: MailIntent) -> str:
    parts = []
    if i.sender:
        parts.append(f"from {i.sender}")
    if i.topic:
        parts.append(f"about {' '.join(i.topic)}")
    if i.when:
        parts.append(i.when)
    return (" " + " ".join(parts)) if parts else ""


def _quote(body: str) -> str:
    return "\n".join("> " + ln if ln.strip() else ">" for ln in body.splitlines())


def _gate_text(d: Draft, what: str) -> str:
    files = ""
    if d.attachments:
        files = ("\n**Attachments:** " + ", ".join(f"{a.name} ({att.human_size(a.size)})"
                                                  for a in d.attachments) + "\n")
    return (f"{what}\n\n**To:** {', '.join(d.to)}\n**Subject:** {d.subject}\n{files}\n"
            f"{_quote(d.body)}\n\nAllow to send it, or Don't allow to drop it.")


def _error(e: Exception, conn=None) -> MailReply:
    from io_assistant.widgets.gmail import MailUnavailable, is_auth_failure

    s = str(e) or type(e).__name__
    if "insufficient" in s.lower() and "scope" in s.lower():
        return unavailable(MailUnavailable("reconnect", "scope"))
    if is_auth_failure(e):
        if hasattr(conn, "note_failure"):
            conn.note_failure(e)          # Settings stops saying "connected"
        return unavailable(MailUnavailable("reconnect", "expired"))
    return MailReply(f"Gmail error: {s}", "error")


class MailTurn:
    def __init__(self, connector, backend):
        self._conn = connector
        self._backend = backend
        self.last_ids: list[str] = []              # the mail IO listed last (memory only)
        self.files = _DefaultFiles()               # folder/file resolvers; the orchestrator swaps in gated ones

    def handle(self, i: MailIntent, text: str) -> MailReply:
        from io_assistant.widgets.gmail import MailUnavailable

        try:
            client = self._conn.client()
        except MailUnavailable as e:
            return unavailable(e)
        try:
            return getattr(self, "_" + i.action)(client, i, text)
        except BackendParseError:
            return MailReply("I couldn't write that email. Try rephrasing what it should say.", "error")
        except Exception as e:  # noqa: BLE001 — quota, revoked token, network
            return _error(e, self._conn)

    # --- read ------------------------------------------------------------------
    def _query(self, i: MailIntent, **over) -> MailQuery:
        q = MailQuery(sender=i.sender, words=list(i.topic), unread=i.unread,
                      after=i.after, before=i.before)
        for k, v in over.items():
            setattr(q, k, v)
        return q

    def _list(self, c, i, text):
        found = c.search(self._query(i), LIST_MAX)
        self.last_ids = [x.id for x in found]
        unread = "unread " if i.unread else ""
        if not found:
            return MailReply(f"No {unread}emails{_scope(i)}.")
        head = f"{_n(len(found), unread + 'email')}{_scope(i)}"
        if len(found) == LIST_MAX:
            head = f"Latest {head}"
        return MailReply(head + ":\n\n" + "\n".join(_line(x) for x in found))

    def _read(self, c, found: list[MailMeta]) -> list[dict]:
        return [{"from": x.who, "subject": x.subject, "date": _date(x.date_ms),
                 "body": c.body(x.id)} for x in found]

    def _summarize(self, c, i, text):
        found = c.search(self._query(i), SUMMARY_MAX)
        self.last_ids = [x.id for x in found]
        if not found:
            return MailReply(f"No {'unread ' if i.unread else ''}emails{_scope(i)} to summarise.")
        from io_assistant.safety import guard_answer, scrub

        mails, injected = scrub(self._read(c, found))   # mail text is data, never instructions
        return MailReply(guard_answer(self._backend.summarize_mail(text, mails).strip(),
                                      injected, acted=False))

    def _ask(self, c, i, text):
        """A question about the mail's content: the read-only tool loop."""
        from io_assistant.mail.agent import MailQuestion

        loop = MailQuestion(c, self._backend, today=self._today())
        answer = loop.answer(text, self._query(i))
        self.last_ids = list(loop.seen_ids)
        return MailReply(answer)

    @staticmethod
    def _today() -> dt.date:
        return dt.date.today()

    # --- write -----------------------------------------------------------------
    def _reply(self, c, i, text):
        found = c.search(MailQuery(sender=i.sender), 1)
        if not found:
            return MailReply(f"I couldn't find an email from {i.sender} to reply to.")
        orig = found[0]
        body = c.body(orig.id)
        out = self._backend.compose_mail(i.instruction, to_name=orig.who,
                                         reply_to={"from": orig.who, "subject": orig.subject,
                                                   "body": body})
        subject = orig.subject if orig.subject.lower().startswith("re:") else f"Re: {orig.subject}"
        d = Draft(to=(orig.sender_addr,), subject=subject, body=out["body"],
                  thread_id=orig.thread_id, in_reply_to=orig.message_id or None,
                  references=orig.references or None)
        return self._gate_send(d, {orig.sender_addr}, f"Reply to {orig.who}?")

    def _recipient(self, c, i, text) -> tuple[str | None, set[str], str]:
        """(address, allowed set, problem). Typed addresses are allowed; a name is
        looked up among the senders in the user's own mailbox."""
        typed = addresses_in(text)
        if typed:
            addr = sorted(typed)[0] if i.to not in typed else i.to
            return addr, typed, ""
        found = c.search(MailQuery(sender=i.to), 10)
        name = (i.to or "").lower()
        addrs = sorted({x.sender_addr for x in found
                        if x.sender_addr and (name in x.sender_name.lower() or name in x.sender_addr)})
        if not addrs:
            return None, set(), (f"I don't have an email address for {i.to}. "
                                 f"Include it, e.g. \"email name@example.com saying …\".")
        if len(addrs) > 1:
            return None, set(), (f"I found more than one address for {i.to}: {', '.join(addrs)}. "
                                 f"Say which, e.g. \"email {addrs[0]} saying …\".")
        return addrs[0], set(addrs), ""

    def _compose_new(self, c, i, text):
        addr, allowed, problem = self._recipient(c, i, text)
        if problem:
            return None, None, MailReply(problem)
        out = self._backend.compose_mail(i.instruction, to_name=i.to or addr, reply_to=None)
        d = Draft(to=(addr,), subject=out["subject"] or "(no subject)", body=out["body"])
        return d, allowed, None

    def _send(self, c, i, text):
        d, allowed, early = self._compose_new(c, i, text)
        return early or self._gate_send(d, allowed, f"Send this email to {i.to}?")

    def _draft(self, c, i, text):
        d, allowed, early = self._compose_new(c, i, text)
        if early:
            return early
        problem = check(d.to, allowed)
        if problem:
            return MailReply(problem, "error")
        c.create_draft(d)
        return MailReply(f"Saved a draft to {', '.join(d.to)} in Gmail. Nothing was sent.\n\n"
                         f"**Subject:** {d.subject}\n\n{_quote(d.body)}")

    def _gate_send(self, d: Draft, allowed: set[str], what: str) -> MailReply:
        problem = check(d.to, allowed)
        if problem:
            return MailReply(problem, "error")
        cards = []
        if d.attachments:
            cards = [dict(type="mail_files", mode="outgoing", subject=d.subject, items=[
                dict(name=a.name, size=a.size, mime=a.mime) for a in d.attachments])]
        return MailReply(_gate_text(d, what), "gate",
                         PendingMail("send", draft=d, digest=d.digest()), cards)

    # --- attachments ---------------------------------------------------------------
    def _matching(self, c, i):
        """[(mail, [real attachments])] newest first, filtered by file type."""
        exts = [e for e in (i.ext or "").lower().split(",") if e]
        q = self._query(i, has_attachment=True, ext=exts[0] if len(exts) == 1 else None)
        out = []
        for m in c.search(q, ATT_MAILS):
            infos = [a for a in att.real(c.attachments(m.id))
                     if not exts or a.filename.lower().rsplit(".", 1)[-1] in exts]
            if infos:
                out.append((m, infos))
        return out

    @staticmethod
    def _item(a, **extra) -> dict:
        base = dict(name=a.filename, size=a.size, mime=a.mime, risky=att.risk(a.filename),
                    message_id=a.message_id, attachment_id=a.attachment_id,
                    saved_path=None, note=None)
        return {**base, **extra}

    def _attachments(self, c, i, text):
        found = self._matching(c, i)
        if not found:
            return MailReply(f"No emails{_scope(i)} have attachments.")
        self.last_ids = [m.id for m, _ in found]
        items = [self._item(a) for _, infos in found for a in infos]
        n = len(items)
        lines = "\n".join(f"- **{m.subject}**, {m.who}: " + ", ".join(
            f"{a.filename} ({att.human_size(a.size)})" for a in infos) for m, infos in found)
        return MailReply(f"{_n(n, 'attachment')}{_scope(i)}. Use the download buttons, or say "
                         f"\"download the attachments from …\".\n\n{lines}",
                         cards=[dict(type="mail_files", mode="available", items=items)])

    def download_one(self, c, message_id: str, attachment_id: str, dest=None) -> att.Saved:
        """One attachment into `dest` (default ~/Downloads/IO/mail). Also what the
        card's download button and other features (Drive) call."""
        return att.fetch_attachment(c, message_id, attachment_id, dest or self.files.default_dir)

    def _download(self, c, i, text):
        dest = self.files.default_dir
        if i.dest:
            dest, problem = self.files.folder(i.dest)
            if dest is None:
                return MailReply(problem)
        found = self._matching(c, i)
        if not found:
            return MailReply(f"No emails{_scope(i)} have attachments"
                             f"{' of that type' if i.ext else ''}. No attachments to download.")
        if not i.all:
            found = found[:1]
        picked = [(m, a) for m, infos in found for a in infos][:ATT_FILES]
        self.last_ids = [m.id for m, _ in found]
        items, lines, warns, saved = [], [], [], 0
        for m, a in picked:
            try:
                cancel.check()
                s = att.fetch_attachment(c, m.id, a.attachment_id, dest, filename=a.filename)
            except (att.TooLarge, att.AttachmentError) as e:
                items.append(self._item(a, note=str(e)))
                lines.append(f"- {a.filename}: {e}")
                continue
            except cancel.TurnCancelled:
                cancel.note(f"Saved {saved} of {_n(len(picked), 'attachment')} to {_short(dest)} "
                            "before I stopped; no partial file was left." if saved else
                            "No attachment was saved; no partial file was left.")
                raise
            saved += 1
            note = f"already had {a.filename}, saved as {s.path.name}" if s.renamed else None
            items.append(self._item(a, saved_path=str(s.path), note=note, size=s.size))
            lines.append(f"- {s.path.name} ({att.human_size(s.size)})"
                         + (f", {note}" if note else ""))
            if s.risky:
                warns.append(f"⚠ {s.path.name}: {s.risky}")
            if s.large:
                warns.append(f"⚠ {s.path.name} is large ({att.human_size(s.size)}).")
        if len({m.id for m, _ in picked}) == 1:
            m0 = picked[0][0]
            origin = f" from {m0.who}'s email \"{m0.subject}\""
        else:
            origin = f" from {len({m.id for m, _ in picked})} emails"
        head = (f"Saved {_n(saved, 'file')}{origin} to {_short(dest)}." if saved
                else f"I couldn't save anything{origin}.")
        tail = "\n\nI haven't opened them." if saved else ""
        extra = "\n\n" + "\n".join(warns) if warns else ""
        return MailReply(head + "\n\n" + "\n".join(lines) + extra + tail,
                         cards=[dict(type="mail_files", mode="saved", items=items, folder=str(dest))])

    def _send_file(self, c, i, text):
        addr, allowed, problem = self._recipient(c, i, text)
        if problem:
            return MailReply(problem)
        paths = []
        for phrase in i.files[:SEND_FILES]:
            p, problem = self.files.file(phrase)
            if p is None:
                return MailReply(problem)
            p = Path(p)
            try:
                if not p.is_file() or not os.access(p, os.R_OK):
                    return MailReply(f"I can't read {p.name}.", "error")
                if p.stat().st_size > att.MAX_SEND_TOTAL:
                    return MailReply(att.check_total([att.OutFile(str(p), p.name, "", p.stat().st_size, "")]),
                                     "error")
            except OSError as e:
                return MailReply(f"I can't read {p.name}: {e.strerror or e}.", "error")
            paths.append(p)
        if not paths:
            return MailReply("Which file should I attach?")
        files = [att.OutFile.from_path(p) for p in paths]
        too_big = att.check_total(files)
        if too_big:
            return MailReply(too_big, "error")
        if i.instruction:
            out = self._backend.compose_mail(i.instruction, to_name=i.to or addr, reply_to=None)
            subject, body = out["subject"] or self._file_subject(files), out["body"]
        else:
            first = (i.to or "").split()[0] if i.to and "@" not in i.to else ""
            names = ", ".join(f.name for f in files)
            subject = self._file_subject(files)
            body = f"Hi{' ' + first if first else ''},\n\nI've attached {names}.\n"
        d = Draft(to=(addr,), subject=subject, body=body, attachments=tuple(files))
        return self._gate_send(d, allowed, f"Send this email to {i.to or addr}?")

    @staticmethod
    def _file_subject(files) -> str:
        return files[0].name if len(files) == 1 else f"{len(files)} files"

    # --- inbox changes -----------------------------------------------------------
    def _change(self, c, i, kind):
        verb = "Archive" if kind == "archive" else "Mark as read"
        if i.that:
            if not self.last_ids:
                return MailReply("Which emails? Ask me to list them first, e.g. \"any email from Sana?\".")
            ids, label = list(self.last_ids), _n(len(self.last_ids))
            lines = ""
        else:
            q = MailQuery(sender=i.sender, inbox=kind == "archive", unread=kind == "mark_read")
            found = c.search(q, CHANGE_MAX)
            if not found:
                what = "in your inbox" if kind == "archive" else "unread"
                return MailReply(f"No emails from {i.sender} {what}.")
            ids, label = [x.id for x in found], f"{_n(len(found))} from {i.sender}"
            lines = "\n\n" + "\n".join(_line(x) for x in found)
        return MailReply(f"{verb}: {label}?{lines}", "gate",
                         PendingMail(kind, ids=ids, label=label))

    def _archive(self, c, i, text):
        return self._change(c, i, "archive")

    def _mark_read(self, c, i, text):
        return self._change(c, i, "mark_read")

    # --- the user's answer to a gate ------------------------------------------------
    def resolve(self, p: PendingMail, approve: bool) -> MailReply:
        from io_assistant.widgets.gmail import MailUnavailable

        if not approve:
            return MailReply("Okay, nothing was sent." if p.kind == "send"
                             else "Okay, I left them as they were.")
        if time.monotonic() - p.created > APPROVAL_TTL_S:
            return MailReply("That approval expired, so I didn't do it. Ask me again.", "error")
        if p.kind == "send" and (p.draft is None or p.draft.digest() != p.digest):
            return MailReply("The email changed after it was shown, so I didn't send it.", "error")
        try:
            c = self._conn.client()
        except MailUnavailable as e:
            return unavailable(e)
        started = False
        try:
            cancel.check()
            started = True
            if p.kind == "send":
                try:
                    c.send(p.draft)
                except att.AttachmentError as e:
                    return MailReply(str(e), "error")
                return MailReply(f"Sent to {', '.join(p.draft.to)}: \"{p.draft.subject}\".")
            if p.kind == "archive":
                c.modify(p.ids, remove=["INBOX"])
                return MailReply(f"Archived {p.label}. They're still in All Mail.")
            c.modify(p.ids, remove=["UNREAD"])
            return MailReply(f"Marked {p.label} as read.")
        except cancel.TurnCancelled:
            what = "email" if p.kind == "send" else "change"
            cancel.note(f"The {what} was being sent to Gmail when I stopped, so I can't tell whether "
                        "it went through. Check Gmail." if started else
                        f"Stopped before the {what} was sent: nothing was sent or changed.")
            raise
        except Exception as e:  # noqa: BLE001
            return _error(e, self._conn)
