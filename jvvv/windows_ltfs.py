"""Read cartridge identity and file positions from IBM LTFS on Windows."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from functools import lru_cache
import os
from pathlib import Path
import struct
from threading import Lock
from uuid import UUID


LTFS_IDENTITY = "ltfs-volume-uuid"
_api_lock = Lock()


def _ea_request(*names: bytes) -> bytes:
    """Pack a DWORD-aligned list of Windows FILE_GET_EA_INFORMATION entries."""
    entries = []
    for index, name in enumerate(names):
        size = (5 + len(name) + 1 + 3) & ~3
        offset = size if index + 1 < len(names) else 0
        entries.append((struct.pack("<IB", offset, len(name)) + name).ljust(size, b"\0"))
    return b"".join(entries)


_POSITION_REQUEST = _ea_request(b"ltfs.partition", b"ltfs.startblock")


def _parse_position(data: bytes) -> tuple[str, int] | None:
    """Decode FILE_FULL_EA_INFORMATION entries, ignoring unusable positions."""
    attrs = {}
    while True:
        if len(data) < 8:
            return None
        offset, _, name_size, value_size = struct.unpack_from("<IBBH", data)
        start = 8 + name_size + 1
        end = start + value_size
        if end > len(data) or data[start - 1] != 0:
            return None
        attrs[data[8:start - 1].lower()] = data[start:end].rstrip(b"\0")
        if not offset:
            break
        if offset < end or offset % 4:
            return None
        data = data[offset:]
    partition = attrs.get(b"ltfs.partition", b"")
    block = attrs.get(b"ltfs.startblock", b"")
    if len(partition) != 1 or not partition.isalpha() or not block.isdigit() or len(block) > 19:
        return None
    address = int(block)
    if address > 2**63 - 1:
        return None
    return partition.decode("ascii").lower(), address


@lru_cache(maxsize=1)
def _ea_functions():
    kernel = ctypes.WinDLL("kernel32")
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    query = ctypes.WinDLL("ntdll").NtQueryEaFile
    query.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG,
                      wintypes.BOOLEAN, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p,
                      wintypes.BOOLEAN]
    query.restype = wintypes.LONG
    return create, query, close


def file_position(path: Path) -> tuple[str, int] | None:
    """Read the first extent's partition and block without requesting file data."""
    if os.name != "nt":
        return None
    try:
        create, query, close = _ea_functions()
        # FILE_READ_EA, share read/write/delete, OPEN_EXISTING, OPEN_REPARSE_POINT.
        handle = create(str(path), 0x08, 7, None, 3, 0x00200000, None)
        if handle == wintypes.HANDLE(-1).value:
            return None
        try:
            status = (ctypes.c_size_t * 2)()  # IO_STATUS_BLOCK
            buffer = ctypes.create_string_buffer(512)
            result = query(handle, status, buffer, len(buffer), False,
                           _POSITION_REQUEST, len(_POSITION_REQUEST), None, True)
            if result == 0 and status[1] <= len(buffer):
                return _parse_position(buffer.raw[:status[1]])
        finally:
            close(handle)
    except (AttributeError, OSError):
        pass
    return None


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
