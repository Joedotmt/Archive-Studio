"""Move verified originals into a holding folder beside the source project."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from contextlib import ExitStack
import json
import os
from pathlib import Path

from .archive_io import ProjectGuard, _kernel, _open_handle, _win_path, file_identity, hold_folder
from .archive_job import _checked_folder, _scan_tree
from .utils import ConnectedVolumeResolver, physical_disk_key


HOLDING_FOLDER = "TO BE DELETED"


def may_be_project_source(source):
    path = Path(source)
    return (path.is_absolute() and bool(path.name) and ".." not in path.parts
            and HOLDING_FOLDER.casefold() not in (part.casefold() for part in path.parts))


def registered_copies(db, project_id):
    volumes = {v["uuid"]: v for v in db.list_volumes()}
    return [(volumes[row["volume_uuid"]], row) for row in db.archive_records.copy_details(project_id)
            if row["volume_uuid"] in volumes]


def _check_copies(db, copies, files, folders, algorithm):
    # Use the last known catalogue contents, including any more recent rescans.
    distinct = set()
    resolver = ConnectedVolumeResolver()
    for volume, copy in copies:
        prefix = copy["folder"] + "/"
        bounds = (volume["id"], prefix, copy["folder"] + "0")
        root = db.get_folder_by_path(volume["id"], copy["folder"])
        if root is None or root["missing"]:
            continue
        current = {row[0][len(prefix):]: row[1] for row in db.connection.execute(
            "SELECT relative_path,content_hash FROM files WHERE volume_id=? AND relative_path>=? "
            "AND relative_path<? AND missing=0 AND content_hash_algorithm=?", (*bounds, algorithm))}
        current_dirs = {row[0][len(prefix):] for row in db.connection.execute(
            "SELECT relative_path FROM folders WHERE volume_id=? AND relative_path>=? AND relative_path<? AND missing=0",
            bounds)}
        if not folders.issubset(current_dirs) or any(current.get(path) != digest for path, digest in files.items()):
            continue
        attached, status = resolver.resolve_details(volume)
        if status == "Relink Required":
            continue
        disk = physical_disk_key(attached) if attached else None
        distinct.add(("disk", disk) if disk is not None else (volume["identity_kind"], volume["identity_token"].casefold()))
    if len(distinct) < 2:
        raise OSError("Two distinct verified archive drives must still contain the project in the catalogue.")


def _rename_project(kernel, handle, target):
    # Rename the directory held by this handle. ReplaceIfExists stays false.
    class RenameInfo(ctypes.Structure):
        _fields_ = [("flags", wintypes.DWORD), ("root", wintypes.HANDLE),
                    ("length", wintypes.DWORD), ("name", wintypes.WCHAR * 1)]

    encoded = _win_path(target).encode("utf-16-le")
    buffer = ctypes.create_string_buffer(ctypes.sizeof(RenameInfo) + len(encoded))
    info = RenameInfo.from_buffer(buffer)
    info.length = len(encoded)
    ctypes.memmove(ctypes.addressof(buffer) + RenameInfo.name.offset, encoded, len(encoded))
    rename = kernel.SetFileInformationByHandle
    rename.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    rename.restype = wintypes.BOOL
    if not rename(handle, 3, buffer, len(buffer)):  # FileRenameInfo
        raise ctypes.WinError(ctypes.get_last_error())


def move_project_original(db, project_id, *, queued_sources=()):
    records = db.archive_records
    project = records.project(project_id)
    if db.read_only or project is None or records.removal(project_id):
        raise OSError("The saved project is unavailable for moving.")
    source = Path(project["source"])
    if not may_be_project_source(source):
        return None
    if os.name != "nt":
        raise OSError("Automatic source moves require Windows.")
    holding = source.parent / HOLDING_FOLDER
    if db.path.resolve().is_relative_to(source):
        raise OSError("The project location is unsafe to move.")
    target = holding / source.name
    for queued in queued_sources:
        other = Path(queued).resolve()
        if any(other.is_relative_to(path) or path.is_relative_to(other) for path in (source, target)):
            raise OSError("Another archive task still needs this location.")

    rows = list(records.registry.execute(
        "SELECT path,directory,digest FROM archive_entries WHERE project_id=?", (project_id,)))
    if not any(row["directory"] and not row["path"] for row in rows):
        raise OSError("The saved project file list is missing.")
    _check_copies(db, registered_copies(db, project_id),
                  {r["path"]: r["digest"] for r in rows if not r["directory"]},
                  {r["path"] for r in rows if r["directory"] and r["path"]}, project["algorithm"])

    with ExitStack() as locks:
        locks.enter_context(hold_folder(source.parent))
        _checked_folder(source.parent)
        if source.parent.resolve(strict=True) != source.parent:
            raise OSError("The saved project parent now points to a different location.")
        holding.mkdir(exist_ok=True)
        locks.enter_context(hold_folder(holding))
        _checked_folder(holding)
        intent = records.pending_move(project_id)
        if os.path.lexists(target):
            # Recover a successful rename followed by an interrupted catalogue write.
            if intent != json.dumps(file_identity(_checked_folder(target))):
                raise FileExistsError(f"The destination already exists: {target}")
        else:
            kernel = _kernel()
            with _open_handle(kernel, source, 0x10080, 3, 0x02200000) as handle:
                info = _checked_folder(source)
                identity = json.dumps(file_identity(info))
                if not info.st_ino or (intent is not None and intent != identity):
                    raise OSError("The original project folder has changed.")
                with ProjectGuard(source) as guard:
                    entries = _scan_tree(source, guard.check)
                    records.load(project_id, source, project["algorithm"], entries)
                    records.begin_move(project_id, identity)
                    guard.check()
                    _rename_project(kernel, handle, target)
        records.finish_move(project_id, target)
    return target
