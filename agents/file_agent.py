"""FILE AGENT – file operations, organisation, duplicates, storage analysis."""
from __future__ import annotations

from core.computer_control import files
from core.orchestration.registry import registry

F = "files"
STR = {"type": "string"}


def _p(required=(), **props):
    return {"type": "object", "properties": props, "required": list(required)}


def _scoped(base: str, *keys: str):
    """Risk for a file change: ``base`` inside the owner's folders; outside them (system files) it is dangerous and
    privileged – approved on the desktop or with Face ID on the iPhone."""
    def outside(a):
        return any(files.outside_roots(a.get(k)) for k in keys)

    def risk(a):
        if outside(a):
            return "dangerous", "Changes files outside your home folder (system files) – privileged approval."
        return base, ""
    return {"risk": risk, "local_approval_only": outside}


@registry.tool(F, "list_directory", "List a directory's contents.", _p(path=STR, show_hidden={"type": "boolean"}))
def list_directory(a):
    return files.list_dir(a.get("path", "~"), bool(a.get("show_hidden")))


@registry.tool(F, "create_folder", "Create a folder (parents included).", _p(["path"], path=STR), **_scoped("moderate", "path"))
def create_folder(a):
    return files.create_folder(a["path"])


@registry.tool(F, "copy_file", "Copy a file or folder.", _p(["src", "dst"], src=STR, dst=STR), **_scoped("moderate", "dst"))
def copy_file(a):
    return files.copy(a["src"], a["dst"])


@registry.tool(F, "move_file", "Move a file or folder (undoable).", _p(["src", "dst"], src=STR, dst=STR), **_scoped("moderate", "src", "dst"))
def move_file(a):
    return files.move(a["src"], a["dst"])


@registry.tool(F, "rename_file", "Rename a file or folder (undoable).", _p(["path", "new_name"], path=STR, new_name=STR),
               **_scoped("moderate", "path"))
def rename_file(a):
    return files.rename(a["path"], a["new_name"])


@registry.tool(F, "recycle_file", "Delete a file/folder reversibly by moving it to the JARVIS recycle bin.",
               _p(["path"], path=STR), **_scoped("moderate", "path"))
def recycle_file(a):
    return files.recycle(a["path"])


@registry.tool(F, "delete_permanently", "Permanently delete a file or folder (cannot be undone).",
               _p(["path"], path=STR), **_scoped("dangerous", "path"))
def delete_permanently(a):
    return files.delete_permanently(a["path"])


@registry.tool(F, "undo_file_operation", "Undo a previous file operation by its id (from file history).",
               _p(["op_id"], op_id={"type": "integer"}), risk="moderate")
def undo_file_operation(a):
    return files.undo(int(a["op_id"]))


@registry.tool(F, "file_history", "Recent file operations (with ids for undo).", _p(limit={"type": "integer"}))
def file_history(a):
    return files.history(int(a.get("limit") or 30))


@registry.tool(F, "search_files", "Find files/folders whose name contains the query.",
               _p(["query"], query=STR, root=STR, limit={"type": "integer"}))
def search_files(a):
    return files.search(a["query"], a.get("root", "~"), int(a.get("limit") or 50))


@registry.tool(F, "read_document", "Read a text, code, PDF, DOCX or ODT document.", _p(["path"], path=STR))
def read_document(a):
    return files.read_document(a["path"])


@registry.tool(F, "storage_overview", "Disk usage for each mounted filesystem.")
def storage_overview(a):
    return files.storage_overview()


@registry.tool(F, "analyse_folder_sizes", "Sizes of the items inside a folder, largest first.", _p(path=STR))
def analyse_folder_sizes(a):
    return files.analyse(a.get("path", "~"))


@registry.tool(F, "find_large_files", "Find large files.", _p(root=STR, min_mb={"type": "integer"}))
def find_large_files(a):
    return files.large_files(a.get("root", "~"), int(a.get("min_mb") or 200))


@registry.tool(F, "find_duplicates", "Find duplicate files by SHA-256 hash.", _p(root=STR))
def find_duplicates(a):
    return files.duplicates(a.get("root", "~/Downloads"))


@registry.tool(F, "find_temp_files", "Find temporary files and cache folders.", _p(root=STR))
def find_temp_files(a):
    return files.temp_files(a.get("root", "~"))


@registry.tool(F, "organise_preview", "Preview organising a folder's loose files into category subfolders.",
               _p(path=STR))
def organise_preview(a):
    return files.organise_plan(a.get("path", "~/Downloads"))


@registry.tool(F, "organise_folder",
               "Organise a folder (e.g. Downloads, Desktop) by moving files into Images/Documents/Archives/... "
               "subfolders. Every move is undoable.", _p(path=STR), **_scoped("moderate", "path"))
def organise_folder(a):
    return files.organise_apply(a.get("path", "~/Downloads"))


@registry.tool(F, "cleanup_recommendations", "Analyse storage and recommend safe cleanups (duplicates, temp, old downloads).")
def cleanup_recommendations(a):
    return files.cleanup_recommendations()


# ------------------------------------------------------------------ File Commander (stage 4)
@registry.tool(F, "file_info", "Properties of a file or folder: size (folders summed), type, permissions, owner, dates.",
               _p(["path"], path=STR))
def file_info(a):
    return files.info(a["path"])


@registry.tool(F, "compress_files", "Pack files/folders into a new .zip or .tar.gz archive (never overwrites; undoable).",
               _p(["paths", "dest"], paths={"type": "array", "items": STR}, dest={"type": "string", "description": "folder or archive path"},
                  format={"type": "string", "enum": ["zip", "tar.gz"]}), **_scoped("moderate", "dest"))
def compress_files(a):
    return files.compress(a["paths"], a["dest"], a.get("format") or "zip")


@registry.tool(F, "extract_archive", "Unpack a .zip/.tar(.gz/.bz2/.xz) archive into a new folder next to it (or inside dest). "
               "Unsafe archives (paths escaping the folder, links out, devices) are refused; undoable.",
               _p(["archive"], archive=STR, dest=STR), **_scoped("moderate", "archive", "dest"))
def extract_archive(a):
    return files.extract(a["archive"], a.get("dest"))


@registry.tool(F, "open_in_file_commander", "Show a folder in File Commander on the owner's screen (the device that asked).",
               _p(["path"], path=STR, panel={"type": "string", "enum": ["left", "right"]}))
def open_in_file_commander(a, ctx):
    from urllib.parse import quote
    from core.events import bus
    p = files.resolve(a["path"])
    folder = p if p.is_dir() else p.parent
    kind = "desktop" if ctx.principal.client == "desktop" else "remote"
    side = "right" if a.get("panel") == "right" else "left"
    bus.publish("ui.command", {"client": kind, "action": "open", "app": "files", "route": f"files?{side}={quote(str(folder))}"})


# ------------------------------------------------------------------ Download manager
from core import downloads  # noqa: E402

DOWNLOAD_PROPS = {
    "url": {**STR, "description": "http:// or https:// URL to fetch"},
    "filename": {**STR, "description": "Override the destination filename (default: taken from the URL)"},
    "dest_dir": {**STR, "description": "Folder to save into (default: your Downloads folder)"},
    "sha256": {**STR, "description": "Expected SHA-256 checksum – the file is deleted and the download marked "
                                     "failed if it does not match"},
}


@registry.tool(F, "download_file", "Download a file from a URL with real, live progress (size, speed, ETA); "
               "runs in the background and returns at once with a download id. Only http(s) URLs.",
               _p(["url"], **DOWNLOAD_PROPS), risk="moderate")
def download_file(a):
    return downloads.start(a["url"], a.get("filename"), a.get("dest_dir"), a.get("sha256"))


@registry.tool(F, "download_status", "Status of one download (bytes so far, total, speed, ETA, status), or the "
               "recent downloads if no id is given.", _p(download_id={"type": "integer"}, limit={"type": "integer"}))
def download_status(a):
    return downloads.get(int(a["download_id"])) if a.get("download_id") else downloads.recent(int(a.get("limit") or 20))


@registry.tool(F, "pause_download", "Pause an in-progress download (resumable later).",
               _p(["download_id"], download_id={"type": "integer"}), risk="moderate")
def pause_download(a):
    return downloads.pause(int(a["download_id"]))


@registry.tool(F, "resume_download", "Resume a paused or failed download from where it left off (falls back to "
               "restarting if the server does not support resuming).",
               _p(["download_id"], download_id={"type": "integer"}), risk="moderate")
def resume_download(a):
    return downloads.resume(int(a["download_id"]))


@registry.tool(F, "cancel_download", "Cancel a queued or in-progress download and remove the partial file.",
               _p(["download_id"], download_id={"type": "integer"}), risk="moderate")
def cancel_download(a):
    return downloads.cancel(int(a["download_id"]))


@registry.tool(F, "retry_download", "Retry a download that failed, from where it left off.",
               _p(["download_id"], download_id={"type": "integer"}), risk="moderate")
def retry_download(a):
    return downloads.retry(int(a["download_id"]))
    return {"shown": str(folder), "panel": side}
