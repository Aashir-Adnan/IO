"""A thin, testable wrapper over the Gmail v1 service object.

`build_query` turns a validated `MailQuery` into Gmail search syntax — the model
never writes a query string. Bodies are read only when a turn needs them and
are never stored."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import html
import re
import socket
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr

from io_assistant import cancel

MEDIA_MIN = 4 * 1024 * 1024   # above this, send as a media upload
BODY_CAP = 6000          # characters of one message body handed to a summary
_UNSAFE = re.compile(r"[\"(){}\[\]:<>\\]")


def _clean(s: str) -> str:
    """User words → safe Gmail search terms (no operators smuggled in)."""
    return " ".join(_UNSAFE.sub(" ", s or "").split())


@dataclass
class MailQuery:
    sender: str | None = None          # an address or a display name
    words: list[str] = field(default_factory=list)
    unread: bool = False
    important: bool = False
    after: dt.date | None = None       # inclusive
    before: dt.date | None = None      # exclusive
    inbox: bool = False
    has_attachment: bool = False
    ext: str | None = None             # one file extension, e.g. "pdf"


def build_query(q: MailQuery) -> str:
    parts: list[str] = []
    if q.sender:
        s = _clean(q.sender)
        if s:
            parts.append(f'from:"{s}"' if " " in s else f"from:{s}")
    for w in q.words:
        w = _clean(w)
        if w:
            parts.append(f'"{w}"' if " " in w else w)
    if q.unread:
        parts.append("is:unread")
    if q.important:
        parts.append("(is:important OR is:starred)")
    if q.inbox:
        parts.append("in:inbox")
    if q.has_attachment:
        parts.append("has:attachment")
    if q.ext and re.fullmatch(r"[A-Za-z0-9]{1,8}", q.ext):
        parts.append(f"filename:{q.ext.lower()}")
    if q.after:
        parts.append(f"after:{q.after:%Y/%m/%d}")
    if q.before:
        parts.append(f"before:{q.before:%Y/%m/%d}")
    return " ".join(parts)


@dataclass
class MailMeta:
    id: str
    thread_id: str
    sender_name: str
    sender_addr: str
    to: list[str]
    subject: str
    date_ms: int
    snippet: str
    unread: bool
    message_id: str = ""
    references: str = ""

    @property
    def who(self) -> str:
        return self.sender_name or (self.sender_addr.split("@")[0] if self.sender_addr else "Unknown")


@dataclass(frozen=True)
class Draft:
    to: tuple[str, ...]
    subject: str
    body: str
    thread_id: str | None = None
    in_reply_to: str | None = None
    references: str | None = None
    attachments: tuple = ()            # tuple[attachments.OutFile, ...]

    def digest(self) -> str:
        files = "\x1e".join(f"{a.name}\x1d{a.size}\x1d{a.sha256}" for a in self.attachments)
        blob = "\x1f".join([",".join(self.to), self.subject, self.body,
                            self.thread_id or "", self.in_reply_to or "", files])
        return hashlib.sha256(blob.encode()).hexdigest()

    def mime_bytes(self) -> bytes:
        """The RFC 822 message. Attachment bytes are re-read here and must still
        match the hash the user was shown (else AttachmentError)."""
        msg = EmailMessage()
        msg["To"] = ", ".join(self.to)
        msg["Subject"] = self.subject
        if self.in_reply_to:
            msg["In-Reply-To"] = self.in_reply_to
            msg["References"] = (f"{self.references} {self.in_reply_to}".strip()
                                 if self.references else self.in_reply_to)
        msg.set_content(self.body)
        for a in self.attachments:
            maintype, _, subtype = (a.mime or "application/octet-stream").partition("/")
            msg.add_attachment(a.read(), maintype=maintype or "application",
                               subtype=subtype or "octet-stream", filename=a.name)
        return msg.as_bytes()

    def raw(self) -> str:
        return base64.urlsafe_b64encode(self.mime_bytes()).decode()

    def payload(self) -> dict:
        p = {"raw": self.raw()}
        if self.thread_id:
            p["threadId"] = self.thread_id
        return p

    def request(self) -> tuple[dict, object | None]:
        """(body, media_body). Bigger messages go as a media upload — the API's
        JSON `raw` path is meant for small ones."""
        data = self.mime_bytes()
        meta = {"threadId": self.thread_id} if self.thread_id else {}
        if len(data) <= MEDIA_MIN:
            return {"raw": base64.urlsafe_b64encode(data).decode(), **meta}, None
        import io

        from googleapiclient.http import MediaIoBaseUpload
        return meta, MediaIoBaseUpload(io.BytesIO(data), mimetype="message/rfc822", resumable=True)


def _headers(m: dict) -> dict:
    return {h["name"].lower(): h["value"] for h in m.get("payload", {}).get("headers", [])}


def meta_from(m: dict) -> MailMeta:
    h = _headers(m)
    name, addr = parseaddr(h.get("from", ""))
    to = [a for _, a in getaddresses([h.get("to", ""), h.get("cc", "")]) if a]
    return MailMeta(
        id=m["id"], thread_id=m.get("threadId", m["id"]), sender_name=name,
        sender_addr=addr.lower(), to=[a.lower() for a in to],
        subject=h.get("subject") or "(no subject)",
        date_ms=int(m.get("internalDate", 0) or 0), snippet=html.unescape(m.get("snippet", "")),
        unread="UNREAD" in (m.get("labelIds") or []),
        message_id=h.get("message-id", ""), references=h.get("references", ""))


def _b64(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


_TAG = re.compile(r"<(script|style)\b.*?</\1>|<[^>]+>", re.S | re.I)


def html_to_text(s: str) -> str:
    s = re.sub(r"<br\s*/?>|</p>|</div>", "\n", s, flags=re.I)
    s = html.unescape(_TAG.sub("", s))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", s)).strip()


def body_text(payload: dict) -> str:
    """Plain text of a message payload: text/plain preferred, else stripped HTML."""
    plain, rich = [], []

    def walk(p):
        mime = p.get("mimeType", "")
        data = (p.get("body") or {}).get("data")
        if data and mime == "text/plain":
            plain.append(_b64(data))
        elif data and mime == "text/html":
            rich.append(_b64(data))
        for c in p.get("parts") or []:
            walk(c)

    walk(payload)
    text = "\n".join(plain).strip() or html_to_text("\n".join(rich))
    return text[:BODY_CAP]


_META_HEADERS = ["From", "To", "Cc", "Subject", "Date", "Message-ID", "References"]


def _abort_http(http) -> None:
    for conn in list(getattr(http, "connections", {}).values()):
        sock = getattr(conn, "sock", None)
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class GmailClient:
    def __init__(self, service):
        self._s = service

    def _msgs(self):
        return self._s.users().messages()

    def _exec(self, req):
        """req.execute() that a Stop can interrupt: it shuts the open sockets,
        which wakes the blocked read; the failure then reads as a stop."""
        cancel.check()
        http = getattr(self._s, "_http", None)
        with cancel.on_cancel(lambda: _abort_http(http)):
            try:
                return req.execute()
            except Exception:
                cancel.check()
                raise

    def search(self, q: MailQuery | str, n: int = 10) -> list[MailMeta]:
        query = q if isinstance(q, str) else build_query(q)
        refs = self._exec(self._msgs().list(userId="me", q=query, maxResults=n)).get("messages", [])
        out = []
        for ref in refs[:n]:
            m = self._exec(self._msgs().get(userId="me", id=ref["id"], format="metadata",
                                            metadataHeaders=_META_HEADERS))
            out.append(meta_from(m))
        return out

    def body(self, msg_id: str) -> str:
        m = self._exec(self._msgs().get(userId="me", id=msg_id, format="full"))
        return body_text(m.get("payload") or {})

    def attachments(self, msg_id: str):
        from io_assistant.mail.attachments import list_parts

        m = self._exec(self._msgs().get(userId="me", id=msg_id, format="full"))
        return list_parts(msg_id, m.get("payload") or {})

    def attachment_bytes(self, msg_id: str, attachment_id: str) -> bytes:
        r = self._exec(self._msgs().attachments().get(userId="me", messageId=msg_id, id=attachment_id))
        return base64.urlsafe_b64decode(r.get("data", "") + "=" * (-len(r.get("data", "")) % 4))

    def send(self, d: Draft) -> str:
        body, media = d.request()
        kw = {"media_body": media} if media is not None else {}
        return self._exec(self._msgs().send(userId="me", body=body, **kw)).get("id", "")

    def create_draft(self, d: Draft) -> str:
        body, media = d.request()
        kw = {"media_body": media} if media is not None else {}
        return self._exec(self._s.users().drafts()
                          .create(userId="me", body={"message": body}, **kw)).get("id", "")

    def modify(self, ids: list[str], *, add: list[str] = (), remove: list[str] = ()) -> None:
        if not ids:
            return
        self._exec(self._msgs().batchModify(userId="me", body={
            "ids": list(ids), "addLabelIds": list(add), "removeLabelIds": list(remove)}))

    def my_address(self) -> str:
        return (self._exec(self._s.users().getProfile(userId="me")).get("emailAddress") or "").lower()
