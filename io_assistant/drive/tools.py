"""Drive tools for the agent loop (the model proposes; Python decides).

`drive_list` / `drive_download` are reads (a download writes only into IO's own
download folder, never over an existing file); `drive_upload` is a write: the loop
pauses for the user's Allow *before* it runs, and re-checks that the file is the
one that was shown (size + mtime). The model never sees tokens; the upload folder,
size caps and path checks are fixed here."""
from __future__ import annotations

from pathlib import Path

from io_assistant.agent.tools import Param, ToolError, ToolSpec, validate_args
from io_assistant.drive.client import DriveClient, DriveError, DriveFile, human, scan_tree
from io_assistant.drive.connector import DriveConnector, DriveUnavailable

__all__ = ["DriveTools", "DRIVE_SPECS", "DRIVE_NAMES"]

DRIVE_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec("drive_list", "List a folder in the user's Google Drive, or search it by name. "
                           "Use this before drive_download to see what exists.",
             "read", {
                 "folder": Param("string", "Drive folder path like 'Finance/2026'; omit for My Drive",
                                 required=False),
                 "query": Param("string", "only files whose name contains this", required=False)}),
    ToolSpec("drive_download", "Download one file from the user's Google Drive into IO's download "
                               "folder (Google Docs/Sheets/Slides are exported to docx/xlsx/pdf). "
                               "Never overwrites. Returns the local path.",
             "read", {
                 "name": Param("string", "the file's name (as drive_list shows it)"),
                 "folder": Param("string", "Drive folder path it is in", required=False)}),
    ToolSpec("drive_upload", "Upload a local file or folder to the user's Google Drive (into IO's "
                             "own 'IO uploads' folder there). The user is asked to approve first. "
                             "Never replaces anything in Drive.",
             "write", {
                 "path": Param("string", "local file or folder path"),
                 "to_folder": Param("string", "subfolder inside IO uploads, e.g. 'Taxes'", required=False)}),
)
DRIVE_NAMES = {s.name for s in DRIVE_SPECS}
_BY_NAME = {s.name: s for s in DRIVE_SPECS}
LIST_MAX = 30


class DriveTools:
    def __init__(self, connector: DriveConnector, fs):
        self._conn, self._fs = connector, fs
        self._cfg = connector.drive_cfg

    def available(self) -> bool:
        """Connected with every scope? Opens no socket."""
        try:
            self._conn.client().close()
            return True
        except DriveUnavailable:
            return False

    # --- upload approval ---------------------------------------------------------
    def prepare_upload(self, args: dict) -> tuple[str, str, str]:
        """(one-line description, where, fingerprint) for the approval card. Raises ToolError."""
        a = validate_args(_BY_NAME["drive_upload"], args)
        src = self._fs.resolve(a["path"])                 # gate + private-dir checked
        if not src.exists():
            raise ToolError(f"{src}: not found")
        cap = self._cfg.max_upload_mb * 1024 * 1024
        if src.is_file():
            files, size = 1, src.stat().st_size
            if size > cap:
                raise ToolError(f"{src.name} is {human(size)}, over the {human(cap)} upload limit")
        else:
            sc = scan_tree(src)
            files, size = sc.files, sc.bytes
            if files == 0:
                raise ToolError(f"{src}: no files to upload")
        where = "/".join(x for x in (self._cfg.upload_folder, (a.get("to_folder") or "").strip("/")) if x)
        from io_assistant.drive.turn import _fingerprint

        return (f"upload {src} ({files} file{'s' if files != 1 else ''}, {human(size)}) to Drive: {where}",
                where, _fingerprint([src]))

    # --- running -------------------------------------------------------------------
    def run(self, name: str, args: dict, *, fingerprint: str | None = None) -> str:
        spec = _BY_NAME.get(name)
        if spec is None:
            raise ToolError(f"unknown drive tool '{name}'")
        a = validate_args(spec, args)
        try:
            client = self._conn.client()
        except DriveUnavailable as e:
            raise ToolError(e.message) from None
        try:
            return getattr(self, "_" + name)(client, a, fingerprint)
        except DriveError as e:
            raise ToolError(e.message) from None
        finally:
            client.close()

    def _drive_list(self, client: DriveClient, a: dict, _fp) -> str:
        folder_id = None
        if a.get("folder"):
            f = client.find_folder(a["folder"])
            if f is None:
                raise ToolError(f"no Drive folder called '{a['folder']}'")
            folder_id = f.id
        files = (client.search(a["query"], folder_id, LIST_MAX) if a.get("query")
                 else client.list_folder(folder_id or "root", LIST_MAX))
        if not files:
            return "(nothing found)"
        return "\n".join(f"{f.name}{'/' if f.is_folder else ''}"
                         + ("" if f.is_folder or f.size is None else f"  {human(f.size)}")
                         for f in files)

    def _drive_download(self, client: DriveClient, a: dict, _fp) -> str:
        folder_id = None
        if a.get("folder"):
            f = client.find_folder(a["folder"])
            if f is None:
                raise ToolError(f"no Drive folder called '{a['folder']}'")
            folder_id = f.id
        want = a["name"].casefold()
        hits = [f for f in client.search(a["name"], folder_id, 50) if not f.is_folder]
        exact = [f for f in hits if f.name.casefold() == want]
        pick = exact or hits
        if not pick:
            raise ToolError(f"no file called '{a['name']}' in Drive")
        if len(pick) > 1:
            raise ToolError("more than one match: " + ", ".join(f.name for f in pick[:6])
                            + ". Call again with the full name.")
        got = client.download(pick[0], Path(self._cfg.download_dir).expanduser(),
                              max_bytes=self._cfg.max_download_mb * 1024 * 1024)
        return f"saved {got} ({human(got.stat().st_size)})"

    def _drive_upload(self, client: DriveClient, a: dict, fingerprint: str | None) -> str:
        from io_assistant.drive.turn import _fingerprint

        src = self._fs.resolve(a["path"])
        if fingerprint is None or _fingerprint([src]) != fingerprint:
            raise ToolError("the file changed after it was shown for approval; ask again")
        cap = self._cfg.max_upload_mb * 1024 * 1024
        dest = "/".join(x for x in (self._cfg.upload_folder, (a.get("to_folder") or "").strip("/")) if x)
        root = client.ensure_folder_path(dest)
        if src.is_dir():
            res = client.upload_tree(src, root.id, max_bytes=cap)
            return f"uploaded folder {res.folder.name} ({res.files} files, {human(res.bytes)}) to Drive: {dest}"
        up: DriveFile = client.upload_file(src, root.id, max_bytes=cap)
        return f"uploaded {up.name} ({human(src.stat().st_size)}) to Drive: {dest}"
