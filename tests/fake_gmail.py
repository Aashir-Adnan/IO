"""An in-memory stand-in for the googleapiclient Gmail v1 service object —
records every write so tests can prove what was (and wasn't) sent."""
from __future__ import annotations

import base64


class _Exec:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


def b64(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def attach_part(mid, n, filename, mime, data: bytes | None, *, inline=False, size=None,
                embedded=False):
    """A MIME part like Gmail returns it. `data` is the attachment's bytes
    (kept under `_data`, which the real API never sends; the fake's
    attachments().get serves it). `embedded` puts small data inline in the
    part (no attachmentId), as Gmail does for tiny parts."""
    hdrs = [{"name": "Content-Type", "value": mime}]
    if inline:
        hdrs += [{"name": "Content-Disposition", "value": "inline"},
                 {"name": "Content-ID", "value": f"<cid{n}@mail.example>"}]
    else:
        hdrs.append({"name": "Content-Disposition", "value": f'attachment; filename="{filename}"'})
    body = {"size": size if size is not None else len(data or b"")}
    if embedded:
        body["data"] = base64.urlsafe_b64encode(data or b"").decode()
    else:
        body["attachmentId"] = f"att-{mid}-{n}"
        body["_data"] = data
    return {"partId": str(n), "mimeType": mime, "filename": filename, "headers": hdrs, "body": body}


def message(mid, *, frm, subject="", to="me@example.com", body="", html=None,
            unread=True, date_ms=1790000000000, thread=None, msgid=None, snippet="",
            attachments=(), nested=False):
    """`attachments`: part dicts from attach_part. `nested` wraps them in
    multipart/mixed > multipart/related > ... like a real forwarded mail."""
    headers = [{"name": "From", "value": frm}, {"name": "To", "value": to},
               {"name": "Message-ID", "value": msgid or f"<{mid}@mail.example>"}]
    if subject:
        headers.append({"name": "Subject", "value": subject})
    if html is not None:
        payload = {"mimeType": "multipart/alternative", "headers": headers, "parts": [
            {"mimeType": "text/html", "body": {"data": b64(html)}}]}
    else:
        payload = {"mimeType": "multipart/alternative", "headers": headers, "parts": [
            {"mimeType": "text/plain", "body": {"data": b64(body)}}]}
    if attachments:
        text_part = payload
        payload = {"mimeType": "multipart/mixed", "headers": headers, "parts": [text_part]}
        if nested:
            payload["parts"] = [{"mimeType": "multipart/related", "parts": [
                text_part, {"mimeType": "multipart/mixed", "parts": list(attachments)}]}]
        else:
            payload["parts"] += list(attachments)
    return {"id": mid, "threadId": thread or f"t-{mid}", "internalDate": str(date_ms),
            "labelIds": ["INBOX"] + (["UNREAD"] if unread else []),
            "snippet": snippet or body[:60], "payload": payload}


class FakeGmailService:
    """`messages` is a list of message dicts (newest first). `matches(q)` picks
    which ones a search returns; by default every search returns them all."""

    def __init__(self, messages=(), *, matches=None, fail=None, me="me@example.com"):
        self.messages = list(messages)
        self.matches = matches or (lambda q, ms: ms)
        self.fail = fail
        self.me = me
        self.queries: list[str] = []
        self.get_formats: list[str] = []
        self.sent: list[dict] = []
        self.drafts: list[dict] = []
        self.modified: list[dict] = []
        self.attachment_gets: list[tuple[str, str]] = []
        self.sent_media: list[bytes] = []      # message/rfc822 bodies sent via media_body
        self.draft_media: list[bytes] = []

    def _boom(self):
        if self.fail:
            raise self.fail

    def users(self):
        svc = self

        class Messages:
            def list(self, **kw):
                svc._boom()
                svc.queries.append(kw.get("q", ""))
                found = svc.matches(kw.get("q", ""), svc.messages)[: kw.get("maxResults", 100)]
                return _Exec(lambda: {"messages": [{"id": m["id"]} for m in found]} if found else {})

            def get(self, **kw):
                svc._boom()
                svc.get_formats.append(kw.get("format"))
                m = next(x for x in svc.messages if x["id"] == kw["id"])
                return _Exec(lambda: m)

            def attachments(self):
                return Attachments()

            def send(self, **kw):
                svc._boom()
                if kw.get("media_body") is not None:
                    mb = kw["media_body"]
                    svc.sent_media.append(mb.getbytes(0, mb.size()))
                svc.sent.append(kw["body"])
                return _Exec(lambda: {"id": f"sent{len(svc.sent)}"})

            def batchModify(self, **kw):
                svc._boom()
                svc.modified.append(kw["body"])
                return _Exec(lambda: {})

        class Attachments:
            def get(self, **kw):
                svc._boom()
                svc.attachment_gets.append((kw["messageId"], kw["id"]))
                m = next(x for x in svc.messages if x["id"] == kw["messageId"])

                def find(p):
                    if (p.get("body") or {}).get("attachmentId") == kw["id"]:
                        return p
                    for c in p.get("parts") or []:
                        if (f := find(c)):
                            return f
                part = find(m["payload"])
                data = part["body"]["_data"]
                return _Exec(lambda: {"size": len(data), "data":
                                      base64.urlsafe_b64encode(data).decode().rstrip("=")})

        class Drafts:
            def create(self, **kw):
                svc._boom()
                if kw.get("media_body") is not None:
                    mb = kw["media_body"]
                    svc.draft_media.append(mb.getbytes(0, mb.size()))
                svc.drafts.append(kw["body"])
                return _Exec(lambda: {"id": f"d{len(svc.drafts)}"})

        class Users:
            def messages(self):
                return Messages()

            def drafts(self):
                return Drafts()

            def getProfile(self, **kw):
                return _Exec(lambda: {"emailAddress": svc.me})

        return Users()


def decode_raw(body: dict) -> str:
    raw = body["raw"]
    return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()


def decode_mime(body: dict, media: bytes | None = None):
    """The email.message.EmailMessage that was handed to Gmail (raw or media)."""
    import email
    from email import policy

    raw = media if media is not None else base64.urlsafe_b64decode(
        body["raw"] + "=" * (-len(body["raw"]) % 4))
    return email.message_from_bytes(raw, policy=policy.default)
