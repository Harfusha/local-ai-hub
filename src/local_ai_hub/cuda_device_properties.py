"""Read CUDA device memory topology without creating a context or loading a model."""
from __future__ import annotations

import ctypes
import sys
import threading
from uuid import UUID

_INTEGRATED_ATTRIBUTE = 18  # CU_DEVICE_ATTRIBUTE_INTEGRATED
_cache: dict[str, bool] = {}
_lock = threading.Lock()


class _CudaUuid(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]


def _load_driver():
    if sys.platform == "win32":
        # Restrict DLL lookup to the Windows system directory.
        return ctypes.WinDLL("nvcuda.dll", winmode=0x00000800)
    if sys.platform.startswith("linux"):
        return ctypes.CDLL("libcuda.so.1")
    return None


def _query_integrated(driver) -> dict[str, bool]:
    if driver is None:
        return {}
    try:
        get_uuid = getattr(driver, "cuDeviceGetUuid_v2", None) or driver.cuDeviceGetUuid
        signatures = ((driver.cuInit, [ctypes.c_uint]),
                      (driver.cuDeviceGetCount, [ctypes.POINTER(ctypes.c_int)]),
                      (driver.cuDeviceGet, [ctypes.POINTER(ctypes.c_int), ctypes.c_int]),
                      (get_uuid, [ctypes.POINTER(_CudaUuid), ctypes.c_int]),
                      (driver.cuDeviceGetAttribute, [ctypes.POINTER(ctypes.c_int), ctypes.c_int, ctypes.c_int]))
        for function, args in signatures:
            function.argtypes, function.restype = args, ctypes.c_int
        count = ctypes.c_int()
        if driver.cuInit(0) != 0 or driver.cuDeviceGetCount(ctypes.byref(count)) != 0 or not 0 < count.value <= 64:
            return {}
        result, duplicate = {}, set()
        for ordinal in range(count.value):
            device, identity, integrated = ctypes.c_int(), _CudaUuid(), ctypes.c_int()
            if (driver.cuDeviceGet(ctypes.byref(device), ordinal) != 0
                    or get_uuid(ctypes.byref(identity), device.value) != 0
                    or driver.cuDeviceGetAttribute(ctypes.byref(integrated), _INTEGRATED_ATTRIBUTE, device.value) != 0
                    or integrated.value not in (0, 1)):
                continue
            key = "GPU-" + str(UUID(bytes=bytes(identity.bytes)))
            if key in result:
                duplicate.add(key)
            result[key] = bool(integrated.value)
        return {key: value for key, value in result.items() if key not in duplicate}
    except (AttributeError, OSError, TypeError, ValueError):
        return {}


def cuda_integrated_by_uuid(identities: list[str]) -> dict[str, bool]:
    """Return only UUID-matched driver facts. Missing devices remain unknown."""
    aliases = {}
    for identity in identities:
        if type(identity) is str and identity.startswith("GPU-"):
            try:
                parsed = UUID(identity[4:])
                if parsed.int:
                    aliases[identity] = "GPU-" + str(parsed)
            except ValueError:
                pass
    wanted = set(aliases.values())
    if not wanted or len(wanted) > 64:
        return {}
    with _lock:
        missing = wanted - _cache.keys()
    if missing:
        try:
            observed = _query_integrated(_load_driver())
        except (OSError, AttributeError):
            observed = {}
        with _lock:
            if len(_cache) + len(wanted) > 256:
                _cache.clear()
            _cache.update({key: value for key, value in observed.items() if key in wanted})
    with _lock:
        return {identity: _cache[key] for identity, key in aliases.items() if key in _cache}
