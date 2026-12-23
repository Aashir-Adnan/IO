"""One chat turn about Drive files: deterministic lookups + templated replies.

No model call anywhere: the intent is parsed by patterns (drive/intent.py), local
paths by drive/localpaths.py, Drive lookups by the REST client. An upload is
proposed as a `PendingDrive` the user must Allow; the approved plan is held
server-side and re-checked (digest of what was shown, expiry) before anything
leaves the machine. Fetching writes only into the folder the user named (or the
default download folder) and never overwrites. Nothing here touches IO's database.

`DriveTurn.propose_upload(paths)` is the entry point other code (the mail
attachment flow) calls to offer "save this to Drive"."""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from pathlib import Path

from io_assistant import cancel
from io_assistant.drive.client import DriveClient, DriveError, DriveFile, human, scan_tree
from io_assistant.drive.connector import DriveUnavailable
from io_assistant.drive.intent import DriveIntent
from io_assistant.progress import emit

APPROVAL_TTL_S = 15 * 60
LIST_MAX, MATCH_MAX = 40, 6


@dataclass
class PendingDrive:
    kind: str                                   # upload
    sources: list[Path]
    dest: str                                   # Drive path under the upload folder ("" = the folder itself)
    label: str
    fingerprint: str
    created: float = field(default_factory=time.monotonic)


@dataclass
class DriveReply:
    message: str
    kind: str = "answer"                        # answer | gate | error
    pending: PendingDrive | None = None
    cards: list[dict] = field(default_factory=list)   # a Connect card when Drive is unavailable


def _unavailable(e) -> DriveReply:
    from io_assistant.connect import connect_card

    return DriveReply(e.message, "error", cards=[connect_card("drive", e.reason)])


def _failed(prefix: str, e) -> DriveReply:
    """A Drive error; auth/scope ones (expired or revoked access) get a Reconnect card."""
    from io_assistant.connect import connect_card

    cards = [connect_card("drive", "reconnect")] if e.kind in ("auth", "scope") else []
    return DriveReply(f"{prefix}Drive: {e.message}", "error", cards=cards)


def _n(k: int, word: str) -> str:
    return f"{k} {word}{'' if k == 1 else 's'}"


def _date(iso: str) -> str:
    return iso[:10] if iso else ""


def _line(f: DriveFile) -> str:
    if f.is_folder:
        return f"- **{f.name}/**"
    bits = [b for b in (human(f.size) if f.size is not None else "", _date(f.modified)) if b]
    return f"- {f.name}" + (f" ({', '.join(bits)})" if bits else "")


def _fingerprint(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for root in sorted(paths, key=str):
        items = [(root, root.name)] if root.is_file() else scan_tree(root).paths
        for p, rel in items:
            st = p.stat()
            h.update(f"{p}|{rel}|{st.st_size}|{st.st_mtime_ns}\n".encode())
    return h.hexdigest()


def _tilde(p: Path) -> str:
    try:
        return "~/" + str(p.relative_to(Path.home()))
    except ValueError:
        return str(p)


class DriveTurn:
    def __init__(self, connector):
        self._conn = connector
        self._cfg = connector.drive_cfg
        self.last_path: Path | None = None      # the file IO last downloaded / saved (memory only)

    # --- entry ------------------------------------------------------------------
    def handle(self, i: DriveIntent, local) -> DriveReply:
        try:
            client = self._conn.client()
        except DriveUnavailable as e:
            return _unavailable(e)
        try:
            if i.action == "upload":
                return self._upload(client, i, local)
            return getattr(self, "_" + i.action)(client, i, local)
        except DriveError as e:
            return _failed("", e)
        finally:
            client.close()

    # --- reading ----------------------------------------------------------------
    def _folder(self, client: DriveClient, path: str | None) -> DriveFile | DriveReply:
        if not path:
            return DriveFile("root", "My Drive", "application/vnd.google-apps.folder")
        f = client.find_folder(path)
        return f or DriveReply(f"I couldn't find a Drive folder called \"{path}\".", "answer")

    def _list(self, client, i: DriveIntent, local) -> DriveReply:
        folder = self._folder(client, i.folder)
        if isinstance(folder, DriveReply):
            return folder
        emit("Checking your Drive", i.folder or "My Drive")
        files = client.list_folder(folder.id, LIST_MAX + 1)
        where = f"Drive folder **{folder.name}**" if i.folder else "your Drive"
        if not files:
            return DriveReply(f"Nothing in {where}.")
        more = len(files) > LIST_MAX
        shown = files[:LIST_MAX]
        return DriveReply(f"In {where} ({_n(len(shown), 'item')}{'+' if more else ''}):\n\n"
                          + "\n".join(_line(f) for f in shown)
                          + ("\n\n…and more. Name a folder to look inside." if more else ""))

    def _search(self, client, i: DriveIntent, local) -> DriveReply:
        emit("Searching your Drive", i.what)
        found = client.search(i.what, limit=LIST_MAX)
        if not found:
            return DriveReply(f"I didn't find anything called \"{i.what}\" in your Drive.")
        return DriveReply(f"{_n(len(found), 'match')} for \"{i.what}\" in your Drive:\n\n"
                          + "\n".join(_line(f) for f in found))

    def _download(self, client, i: DriveIntent, local) -> DriveReply:
        dest_dir = Path(self._cfg.download_dir).expanduser()
        if i.dest:
            r = local.folder(i.dest)
            if r.path is None:
                return DriveReply(self._problem(r), "error")
            dest_dir = r.path
        folder = self._folder(client, i.folder)
        if isinstance(folder, DriveReply):
            return folder
        emit("Searching your Drive", i.what)
        found = [f for f in client.search(i.what, folder.id if i.folder else None, 50) if not f.is_folder]
        want = i.what.casefold()
        exact = [f for f in found if f.name.casefold() == want
                 or f.name.casefold().rsplit(".", 1)[0] == want]
        pick = exact if exact else found
        if not pick:
            return DriveReply(f"I didn't find a file called \"{i.what}\" in your Drive"
                              + (f" folder {i.folder}" if i.folder else "") + ".")
        if len(pick) > 1:
            return DriveReply(f"I found {len(pick)} files that match \"{i.what}\". Say the full name of "
                              "the one you want:\n\n" + "\n".join(_line(f) for f in pick[:MATCH_MAX]))
        f = pick[0]
        emit("Downloading from Drive", f.name)
        got = client.download(f, dest_dir, max_bytes=self._cfg.max_download_mb * 1024 * 1024,
                              progress=lambda d, t: emit("Downloading from Drive",
                                                         f"{f.name}: {human(d)}" + (f" of {human(t)}" if t else "")))
        self.last_path = got
        note = "\nGoogle's own format, so I exported it for you." if f.is_google_doc else ""
        renamed = f"\nA file with that name was already there, so this one is `{got.name}`." \
            if got.name != Path(f.name).name and not f.is_google_doc else ""
        return DriveReply(f"Saved **{got.name}** ({human(got.stat().st_size)}) to `{_tilde(got.parent)}`.{note}{renamed}")

    @staticmethod
    def _problem(r) -> str:
        if not r.options:
            return r.problem
        return r.problem + "\n\n" + "\n".join(f"- `{_tilde(p)}`" for p in r.options) + \
            "\n\nSay which one with its full path."

    # --- uploading ---------------------------------------------------------------
    def _upload(self, client, i: DriveIntent, local) -> DriveReply:
        if i.that:
            if self.last_path is None or not self.last_path.exists():
                return DriveReply("Which file? Give me its name or path, e.g. "
                                  "\"upload ~/Documents/report.pdf to my Drive\".")
            return self._propose([self.last_path], i.folder)
        r = local.source(i.what)
        if r.path is None:
            return DriveReply(self._problem(r), "error")
        return self._propose([r.path], i.folder)

    def propose_upload(self, paths: list[Path], folder: str | None = None) -> DriveReply:
        """Offer to upload local file(s)/folder(s) (e.g. a saved mail attachment). Returns a
        gate: nothing is sent until the user allows it (`resolve`). Reply "answer"/"error"
        if Drive isn't connected or the files can't go."""
        try:
            self._conn.client().close()
        except DriveUnavailable as e:
            return _unavailable(e)
        return self._propose([Path(p) for p in paths], folder)

    def _propose(self, paths: list[Path], folder: str | None) -> DriveReply:
        cap = self._cfg.max_upload_mb * 1024 * 1024
        files = nbytes = 0
        skipped: list[str] = []
        names = []
        for p in paths:
            if not p.exists():
                return DriveReply(f"{p.name} isn't there any more.", "error")
            if p.is_file():
                items = [(p, p.name)]
            elif p.is_dir():
                sc = scan_tree(p)
                items, skipped = sc.paths, skipped + [f"{p.name}/{s}" for s in sc.skipped]
            else:
                return DriveReply(f"{p.name}: not a file or folder I can upload.", "error")
            for fp, rel in items:
                size = fp.stat().st_size
                if size > cap:
                    return DriveReply(f"{rel} is {human(size)}, over the {human(cap)} upload limit.", "error")
                files, nbytes = files + 1, nbytes + size
            names.append(f"{_tilde(p)}{'/' if p.is_dir() else ''}")
        if files == 0:
            return DriveReply("There are no files to upload there.", "error")
        dest = (folder or "").strip().strip("/")
        where = "/".join(x for x in (self._cfg.upload_folder, dest) if x)
        what = ", ".join(names)
        label = f"{what} ({_n(files, 'file')}, {human(nbytes)})"
        text = (f"Upload to your Google Drive?\n\n**What:** {label}\n**Where:** {where}"
                + (f"\n**Not included:** {', '.join(skipped[:5])}{'…' if len(skipped) > 5 else ''}" if skipped else "")
                + "\n\nExisting Drive files are never replaced. Allow to upload, or Don't allow.")
        return DriveReply(text, "gate", PendingDrive("upload", paths, dest, label, _fingerprint(paths)))

    # --- the user's answer to a gate -----------------------------------------------
    def resolve(self, p: PendingDrive, approve: bool) -> DriveReply:
        if not approve:
            return DriveReply("Okay, nothing was uploaded.")
        if time.monotonic() - p.created > APPROVAL_TTL_S:
            return DriveReply("That approval expired, so I didn't upload anything. Ask me again.", "error")
        if any(not s.exists() for s in p.sources) or _fingerprint(p.sources) != p.fingerprint:
            return DriveReply("The files changed after I showed them, so I didn't upload. Ask me again.", "error")
        try:
            client = self._conn.client()
        except DriveUnavailable as e:
            return _unavailable(e)
        cap = self._cfg.max_upload_mb * 1024 * 1024
        done, sent, links = 0, 0, []
        tree = [0]                              # files of the folder being sent that are up
        try:
            root = client.ensure_folder_path("/".join(x for x in (self._cfg.upload_folder, p.dest) if x))
            for src in p.sources:
                if src.is_dir():
                    res = client.upload_tree(
                        src, root.id, max_bytes=cap,
                        progress=lambda rel, d, t: (tree.__setitem__(0, d),
                                                    emit("Uploading to Drive", f"{rel} ({d}/{t})")))
                    done, sent, tree[0] = done + res.files, sent + res.bytes, 0
                    links.append(f"[{res.folder.name}/]({res.folder.link})" if res.folder.link else res.folder.name)
                else:
                    emit("Uploading to Drive", src.name)
                    up = client.upload_file(
                        src, root.id, max_bytes=cap,
                        progress=lambda d, t, n=src.name: emit("Uploading to Drive", f"{n}: {human(d)} of {human(t)}"))
                    done, sent = done + 1, sent + (up.size or src.stat().st_size)
                    renamed = f" (saved as `{up.name}`: that name was taken)" if up.name != src.name else ""
                    links.append((f"[{up.name}]({up.link})" if up.link else up.name) + renamed)
        except cancel.TurnCancelled:
            n = done + tree[0]
            total = sum(scan_tree(s).files if s.is_dir() else 1 for s in p.sources)
            cancel.note(
                f"Drive upload stopped after {n} of {_n(total, 'file')}; the file being sent when "
                "I stopped was cut off, so check Drive if it matters." if n else
                "Nothing was uploaded to Drive (only empty folders may have been created).")
            raise
        except DriveError as e:
            got = f"Uploaded {_n(done, 'file')} before it stopped. " if done else ""
            return _failed(got, e)
        finally:
            client.close()
        where = "/".join(x for x in (self._cfg.upload_folder, p.dest) if x)
        return DriveReply(f"Uploaded {_n(done, 'file')} ({human(sent)}) to Drive → {where}: " + ", ".join(links))
