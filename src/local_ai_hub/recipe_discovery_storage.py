"""Best-effort, read-only storage media evidence for recipe discovery."""

from __future__ import annotations

import os
from pathlib import Path
import struct
import sys


def _seek_penalty_media(data: bytes) -> str | None:
    # DEVICE_SEEK_PENALTY_DESCRIPTOR has two DWORDs followed by a BOOLEAN.
    if len(data) < 9:
        return None
    version, size = struct.unpack_from("<II", data)
    if version < 9 or size < 9 or size > len(data) or data[8] not in (0, 1):
        return None
    return "rotational" if data[8] else "non_rotational"


def _windows_media(path: Path) -> str | None:
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    volume_path = kernel.GetVolumePathNameW
    volume_path.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    volume_path.restype = wintypes.BOOL
    volume_name = kernel.GetVolumeNameForVolumeMountPointW
    volume_name.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    volume_name.restype = wintypes.BOOL
    open_volume = kernel.CreateFileW
    open_volume.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    open_volume.restype = wintypes.HANDLE
    ioctl = kernel.DeviceIoControl
    ioctl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                      wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    ioctl.restype = wintypes.BOOL
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    mount, name = ctypes.create_unicode_buffer(32768), ctypes.create_unicode_buffer(32768)
    if not volume_path(str(path), mount, len(mount)) or not volume_name(mount.value, name, len(name)):
        return None
    handle = open_volume(name.value.rstrip("\\"), 0, 3, None, 3, 0, None)
    if handle == ctypes.c_void_p(-1).value:
        return None
    try:
        # StorageDeviceSeekPenaltyProperty, PropertyStandardQuery.
        query = ctypes.create_string_buffer(struct.pack("<IIBxxx", 7, 0, 0))
        output = ctypes.create_string_buffer(64)
        returned = wintypes.DWORD()
        if not ioctl(handle, 0x2D1400, query, 12, output, len(output), ctypes.byref(returned), None):
            return None
        return _seek_penalty_media(output.raw[:returned.value])
    finally:
        close(handle)


def _linux_media(path: Path, sys_root: Path = Path("/sys/dev/block")) -> str | None:
    device = path.stat().st_dev
    entry = (sys_root / f"{os.major(device)}:{os.minor(device)}").resolve(strict=True)
    if (entry / "partition").exists():
        entry = entry.parent
    # Stacked devices and virtual filesystems do not prove physical media.
    if "/virtual/" in str(entry) or ((entry / "slaves").is_dir() and any((entry / "slaves").iterdir())):
        return None
    value = (entry / "queue" / "rotational").read_text(encoding="ascii").strip()
    return {"0": "non_rotational", "1": "rotational"}.get(value)


def recipe_storage_media(path: Path) -> dict:
    """Report OS media hints for the volume containing a local path."""
    source = "windows_storage_seek_penalty" if sys.platform == "win32" else (
        "linux_sysfs_rotational" if sys.platform.startswith("linux") else "unavailable")
    media = None
    try:
        if path.is_absolute() and not str(path).startswith(("\\\\", "//")):
            if sys.platform == "win32":
                media = _windows_media(path)
            elif sys.platform.startswith("linux"):
                media = _linux_media(path)
    except (AttributeError, OSError, TypeError, ValueError):
        pass
    return {"media_type": media, "status": "os_reported" if media else "unknown", "source": source}
