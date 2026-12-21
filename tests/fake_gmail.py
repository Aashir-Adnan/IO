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


def message(mid, *, frm, subject="", to="me@example.com", body="", html=None,
            unread=True, date_ms=1790000000000, thread=None, msgid=None, snippet=""):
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

            def send(self, **kw):
                svc._boom()
                svc.sent.append(kw["body"])
                return _Exec(lambda: {"id": f"sent{len(svc.sent)}"})

            def batchModify(self, **kw):
                svc._boom()
                svc.modified.append(kw["body"])
                return _Exec(lambda: {})

        class Drafts:
            def create(self, **kw):
                svc._boom()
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
