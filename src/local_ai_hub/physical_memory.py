"""Read installed physical memory from OS firmware interfaces when available.

Unknown or incomplete firmware reports are never replaced with free memory
or OS-visible page counts. Windows keeps its existing dedicated sampler.
"""
from __future__ import annotations

import ctypes
from pathlib import Path
import sys


def _smbios_memory_device_bytes(raw: bytes) -> int | None:
    """Decode the Size field of one SMBIOS type 17 structure."""
    if len(raw) < 0x15 or raw[0] != 17 or not 0x15 <= raw[1] <= len(raw):
        return None
    size = int.from_bytes(raw[0x0C:0x0E], "little")
    if size == 0:
        return 0  # Empty memory device.
    if size == 0xFFFF:
        return None
    # Count only known volatile system-memory types. Persistent, video and
    # unreported memory must not inflate the installed RAM ceiling.
    if raw[0x12] not in {0x03, 0x04, 0x06, 0x07, 0x0F, 0x12, 0x13, 0x14,
                         0x18, 0x19, 0x1A, 0x1B, 0x1C, 0x1D, 0x1E, 0x20, 0x21, 0x22, 0x23, 0x24}:
        return None
    if raw[1] >= 0x3C and int.from_bytes(raw[0x34:0x3C], "little") != 0:
        return None
    if size == 0x7FFF:
        if raw[1] < 0x20:
            return None
        extended = int.from_bytes(raw[0x1C:0x20], "little")
        if not 0 < extended < 0x80000000:
            return None
        return extended * 1024**2
    magnitude = size & 0x7FFF
    return magnitude * (1024 if size & 0x8000 else 1024**2) if magnitude else None


def _linux_installed_memory(root: Path = Path("/sys/firmware/dmi/entries")) -> int | None:
    try:
        entries = list(root.glob("17-*"))
        if not 1 <= len(entries) <= 256:
            return None
        total = 0
        for entry in entries:
            with (entry / "raw").open("rb") as stream:
                raw = stream.read(4097)
            if len(raw) > 4096:
                return None
            size = _smbios_memory_device_bytes(raw)
            if size is None:
                return None
            total += size
        return total if 0 < total < 2**64 else None
    except OSError:
        return None


def _macos_installed_memory() -> int | None:
    try:
        sysctl = ctypes.CDLL(None, use_errno=True).sysctlbyname
        sysctl.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                           ctypes.c_void_p, ctypes.c_size_t]
        sysctl.restype = ctypes.c_int
        value = ctypes.c_uint64()
        size = ctypes.c_size_t(ctypes.sizeof(value))
        if sysctl(b"hw.memsize", ctypes.byref(value), ctypes.byref(size), None, 0) != 0:
            return None
        return value.value if size.value == ctypes.sizeof(value) and value.value > 0 else None
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def posix_installed_memory_bytes() -> int | None:
    if sys.platform.startswith("linux"):
        return _linux_installed_memory()
    if sys.platform == "darwin":
        return _macos_installed_memory()
    return None


def detect_local_recipe_hardware(**kwargs):
    """Use firmware memory for local discovery without altering supplied snapshots."""
    from .recipe_discovery_hardware import detect_recipe_discovery_hardware

    if "installed_ram_sampler" not in kwargs and (sys.platform.startswith("linux") or sys.platform == "darwin"):
        kwargs["installed_ram_sampler"] = posix_installed_memory_bytes
    return detect_recipe_discovery_hardware(**kwargs)
