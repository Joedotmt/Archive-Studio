"""Read cartridge identity from the installed IBM Storage Archive service."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
from threading import Lock
from uuid import UUID


LTFS_IDENTITY = "ltfs-volume-uuid"
_api_lock = Lock()


class _Drive(ctypes.Structure):
    # Field order follows the LTFSDRIVE declaration in IBM's LTFS C API.
    _fields_ = [(name, wintypes.LPCWSTR) for name in (
        "address", "drive_id", "firmware", "letter", "drive_serial", "state",
        "volume_name", "volume_serial", "volume_uuid",
    )]


def _installation_directory() -> Path:
    import winreg

    service_key = r"SYSTEM\CurrentControlSet\Services\LtfsMgmtSvc"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, service_key) as key:
        image, _ = winreg.QueryValueEx(key, "ImagePath")
    executable = Path(os.path.expandvars(image).strip('"'))
    if not executable.is_absolute() or executable.name.casefold() != "ltfsmgmtsvc.exe":
        raise OSError("Could not locate the IBM LTFS installation.")
    return executable.parent


def cartridge_uuid(drive: str) -> str:
    """Return the mounted medium's UUID without opening files on the tape."""
    try:
        folder = _installation_directory()
        with _api_lock, os.add_dll_directory(folder):
            api = ctypes.CDLL(str(folder / "LtfsCApi10.dll"))
            if api.LtfsCApi_Initialize() != 0:
                return ""
            try:
                drives = ctypes.POINTER(_Drive)()
                count = ctypes.c_int()
                if api.LtfsCApi_GetDrives(ctypes.byref(count), ctypes.byref(drives)) != 0:
                    return ""
                letter = drive.rstrip(":").casefold()
                for entry in drives[:count.value] if drives else ():
                    if (entry.letter or "").rstrip(":").casefold() == letter and entry.volume_uuid:
                        return str(UUID(entry.volume_uuid))
            finally:
                api.LtfsCApi_Terminate()
    except (AttributeError, OSError, ValueError):
        return ""
    return ""
