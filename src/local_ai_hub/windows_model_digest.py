"""Stream large model files through the Windows SHA-256 provider."""
from __future__ import annotations

import ctypes
from typing import BinaryIO


def sha256_stream(source: BinaryIO) -> str:
    # Use the system DLL only. Handles are pointer-sized on 64-bit Windows.
    dll = ctypes.WinDLL("bcrypt.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    handle = ctypes.c_void_p
    out_handle = ctypes.POINTER(handle)
    size = ctypes.c_uint32

    def bind(name, *args):
        function = getattr(dll, name)
        function.argtypes = args
        function.restype = ctypes.c_int32
        return function

    def check(status: int) -> None:
        if status != 0:
            raise OSError(f"SHA-256 provider failed with NTSTATUS 0x{status & 0xffffffff:08x}")

    open_provider = bind("BCryptOpenAlgorithmProvider", out_handle, ctypes.c_wchar_p, ctypes.c_wchar_p, size)
    create = bind("BCryptCreateHash", handle, out_handle, handle, size, handle, size, size)
    update = bind("BCryptHashData", handle, handle, size, size)
    finish = bind("BCryptFinishHash", handle, handle, size, size)
    destroy = bind("BCryptDestroyHash", handle)
    close = bind("BCryptCloseAlgorithmProvider", handle, size)
    provider, digest = handle(), handle()
    check(open_provider(ctypes.byref(provider), "SHA256", None, 0))
    try:
        check(create(provider, ctypes.byref(digest), None, 0, None, 0, 0))
        try:
            block = ctypes.create_string_buffer(1024 * 1024)
            while True:
                count = source.readinto(block)
                if count == 0:
                    break
                if type(count) is not int or not 0 < count <= len(block):
                    raise OSError("Incomplete model file read")
                check(update(digest, block, count, 0))
            result = ctypes.create_string_buffer(32)
            check(finish(digest, result, len(result), 0))
            return result.raw.hex()
        finally:
            check(destroy(digest))
    finally:
        check(close(provider, 0))

